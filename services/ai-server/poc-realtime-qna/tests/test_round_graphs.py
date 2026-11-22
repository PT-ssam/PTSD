"""LangGraph views of the round judge job and report: routing, rewrite loop, log tags, diagrams (fakes only)."""
import tempfile
import unittest
from unittest.mock import patch

from src.evaluation import AuditStatus, FeedbackAudit, cap_audit_revisions
from src.ai_eval import ai_log, round_graphs as G, round_reports as RR, rounds as R
from tests import test_rounds as T


class JudgeRoutingTest(unittest.TestCase):
    def test_route_after_judgment(self):
        base = {'has_transcript': True, 'allow_followups': True, 'blocked': False,
                'judgment': {'missing_points': ['근거']}}
        self.assertEqual(G.route_after_judgment({**base, 'status': 'complete'}), 'similarity_propagation')
        self.assertEqual(G.route_after_judgment({**base, 'status': 'incomplete'}), 'followup_generation')
        self.assertEqual(G.route_after_judgment({**base, 'status': 'incomplete', 'blocked': True}), 'tts_prefetch')
        self.assertEqual(G.route_after_judgment({**base, 'status': 'incomplete', 'allow_followups': False}), 'tts_prefetch')
        self.assertEqual(G.route_after_judgment({**base, 'status': 'incomplete', 'judgment': {'missing_points': []}}),
                         'tts_prefetch')
        self.assertEqual(G.route_after_judgment({**base, 'status': 'unclassified'}), 'tts_prefetch')
        self.assertEqual(G.route_after_judgment({**base, 'status': 'complete', 'has_transcript': False}), 'tts_prefetch')

    def run_path(self, outcome):
        calls = []
        steps = {
            'judge_step_final_stt': lambda *a: calls.append('final_stt'),
            'judge_step_judgment': lambda *a: calls.append('answer_judgment') or outcome,
            'judge_step_propagation': lambda *a: calls.append('similarity_propagation') or 0,
            'judge_step_followups': lambda *a: calls.append('followup_generation') or 2,
            'judge_step_prefetch': lambda *a: calls.append('tts_prefetch'),
        }
        with patch.multiple(R, **steps), patch.object(R, '_next_select_enabled', lambda: True), \
             patch.object(G, 'run_next_question_graph', lambda *a: calls.append('next_question_select') or {'status': 'selected'}):
            result = G.run_judge_graph('r', None, 't1', None, None, True)
        return calls, result

    def test_judge_graph_paths(self):
        common = {'has_transcript': True, 'judgment': {'missing_points': ['x']}}
        calls, _ = self.run_path({**common, 'status': 'complete', 'blocked': False})
        self.assertEqual(calls, ['final_stt', 'answer_judgment', 'similarity_propagation', 'tts_prefetch'])
        calls, result = self.run_path({**common, 'status': 'incomplete', 'blocked': False})
        self.assertEqual(calls, ['final_stt', 'answer_judgment', 'followup_generation', 'next_question_select', 'tts_prefetch'])
        self.assertEqual(result['followups_added'], 2)
        calls, _ = self.run_path({**common, 'status': 'incomplete', 'blocked': True})
        self.assertEqual(calls, ['final_stt', 'answer_judgment', 'tts_prefetch'])


class QuestionGraphTest(unittest.TestCase):
    def run_question(self, audit_plan):
        plan = list(audit_plan)
        draft = {'headline': '제목', 'feedback': '피드백', 'model_answer': '모범', 'claims': [], 'evidence_refs': []}

        def fake_audit(gateway, ctx, current, revision):
            status = plan.pop(0) if plan else AuditStatus.REWRITE
            return cap_audit_revisions(FeedbackAudit(status=status, reason='검수', rewrite_instructions='고치세요',
                                                     revision_number=revision), max_revisions=RR.MAX_REWRITES)
        scored = {'scores': {ind: {'avg': 3.0, 'reason': 'r'} for ind in RR.INDICATORS}, 'avg': {}}
        with patch.object(RR, 'check_claims', lambda *a: []), \
             patch.object(RR, '_score_thread', lambda *a: scored), \
             patch.object(RR, 'coaching_context', lambda *a: {}), \
             patch.object(RR, 'draft_coaching', lambda *a: dict(draft)), \
             patch.object(RR, 'audit_coaching', fake_audit):
            nodes = [node for update in G.question_graph.stream(
                {'question_id': 'q1', 'thread': {}, 'judges': [], 'items': {}, 'evidence': []},
                config={'configurable': {'gateway': object()}}, stream_mode='updates') for node in update]
        return nodes

    def test_audit_pass_first_time(self):
        self.assertEqual(self.run_question([AuditStatus.PASS]),
                         ['claim_check', 'judge_scoring', 'coaching', 'audit', 'finalize'])

    def test_one_rewrite_then_pass(self):
        self.assertEqual(self.run_question([AuditStatus.REWRITE, AuditStatus.PASS]),
                         ['claim_check', 'judge_scoring', 'coaching', 'audit', 'rewrite', 'coaching', 'audit', 'finalize'])

    def test_rewrite_loop_stops_after_two_then_human_review(self):
        nodes = self.run_question([])
        self.assertEqual(nodes.count('rewrite'), 2)
        self.assertEqual(nodes.count('coaching'), 3)
        self.assertEqual(nodes[-2:], ['human_review', 'finalize'])


class GraphIntegrationTest(T.RoundApiTest):
    """Through the real API: graph nodes keep the ai_log tags and produce the same report."""

    def test_log_tags_reach_model_calls_inside_graph_nodes(self):
        seen = []
        original = T.FakeGateway.generate_json

        def spy(gateway, **kwargs):
            context = ai_log.current_log_context()
            seen.append((kwargs['schema_name'], context.get('purpose'), bool(context.get('round_id'))))
            return original(gateway, **kwargs)
        T.FakeGateway.status_by_question = {'q1': 'incomplete'}
        with patch.object(T.FakeGateway, 'generate_json', spy):
            started = self.start()
            rid = started['round_id']
            self.answer(rid, started['turn']['turn_id'])
            self.settle()
            self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
        self.assertEqual(self.a.get(f'/api/rounds/{rid}/report').status_code, 200)
        purposes = {(name, purpose) for name, purpose, has_round in seen if has_round}
        self.assertIn(('ptssam_answer_judgment', 'answer_judgment'), purposes)
        self.assertIn(('ptssam_dynamic_question_batch', 'followup_generation'), purposes)
        self.assertIn(('ptssam_round_judge_scores', 'report_judge_scoring:J1'), purposes)
        self.assertIn(('ptssam_round_coaching', 'report_coaching'), purposes)
        self.assertIn(('ptssam_round_coaching_audit', 'report_audit'), purposes)
        self.assertTrue(all(has_round for _, _, has_round in seen))
        timing = R.get_round(rid, self.owner)['state']['report_timing']
        self.assertEqual(set(timing), {'prepare_sec', 'scoring_sec', 'feedback_sec', 'total_sec', 'llm_calls'})


class MermaidTest(unittest.TestCase):
    def test_write_mermaid(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = G.write_mermaid(directory)
            judge, report, nxt = (paths[key].read_text(encoding='utf-8') for key in ('judge', 'report', 'next_question'))
        for node in ('final_stt', 'answer_judgment', 'similarity_propagation', 'followup_generation',
                     'next_question_select', 'tts_prefetch'):
            self.assertIn(node, judge)
        for node in ('collect_candidates', 'luna_select', 'store_next'):
            self.assertIn(node, nxt)
        for node in ('prepare', 'claim_check', 'judge_scoring', 'coaching', 'audit', 'rewrite', 'human_review', 'aggregate', 'save'):
            self.assertIn(node, report)

def load_tests(loader, tests, pattern):
    # GraphIntegrationTest reuses RoundApiTest's fixtures only; its inherited API tests already run in test_rounds.
    suite = unittest.TestSuite()
    for case in (JudgeRoutingTest, QuestionGraphTest, MermaidTest):
        suite.addTests(loader.loadTestsFromTestCase(case))
    suite.addTest(GraphIntegrationTest('test_log_tags_reach_model_calls_inside_graph_nodes'))
    return suite


if __name__ == '__main__':
    unittest.main()
