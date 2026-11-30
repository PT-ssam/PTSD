"""Phase 3 bounded agent nodes (follow-up generation, report claim check): flags, caps, timeouts, fallbacks,
output shape, flow trace, and the A/B harness. Fake gateways only — no network, no credentials."""
import copy
import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator

from src import ab_agents
from src.ai_eval import agent_loop as A, agent_nodes as N, round_reports as RR, rounds
from src.ai_eval import dbconn
from src.ai_eval.bedrock_gateway import StructuredOutputError
from src.ai_eval.contracts import named_contract
from tests import test_rounds as T
from tests.test_round_claims import PROPOSAL, RFP, plan

FAST = A.Limits(max_tool_calls=4, timeout_sec=5, tool_timeout_sec=2, result_chars=2000)


def act(action, query='', ref='', source_type=''):
    return {'action': action, 'args': {'query': query, 'ref': ref, 'source_type': source_type}, 'note': '이유'}


class AgentGateway(T.FakeGateway):
    """FakeGateway + scripted agent actions (popped per decision; empty -> final)."""
    actions: list = []
    action_error = None      # exception raised by the action call
    action_delay = 0.0

    def _next(self, payload, schema):
        if AgentGateway.action_delay:
            time.sleep(AgentGateway.action_delay)
        if AgentGateway.action_error is not None:
            raise AgentGateway.action_error
        step = AgentGateway.actions.pop(0) if AgentGateway.actions else act('final')
        return step(payload) if callable(step) else step

    _ptssam_agent_followup_action = _next
    _ptssam_agent_claim_action = _next


def reset_gateway():
    AgentGateway.actions, AgentGateway.action_error, AgentGateway.action_delay = [], None, 0.0
    T.FakeGateway.calls, T.FakeGateway.requests = [], []
    T.FakeGateway.dynamic_count, T.FakeGateway.claim_plan = 2, None


CURRENT = {'id': 'q1', 'question_text': '질문 1: 성능 검증은 어떻게 했나요?', 'criterion_key': '성능/검증',
           'asker': 'J2', 'expert_roles': ['TEC'], 'item_key': 'I1', 'expected_qa_index': 1,
           'evidence_refs': [{**RFP, 'section': '4.5'}]}
EXTRA = {'file_id': 'file-prop', 'source_type': 'PROPOSAL', 'locator': 'p.44', 'section': '3.6',
         'quote': '부하 시험은 2026년 3월 외부 기관에서 수행하였다.'}


def request(asked=()):
    return {'current': copy.deepcopy(CURRENT), 'transcript': '파일럿에서 200명으로 시험했습니다.',
            'missing_points': ['시험 기관'], 'asked_texts': list(asked), 'doc_namespace': ['doc:x']}


def sources(search=None, state=None, analysis=None):
    return N.FollowupSources(search=search or (lambda q, st, limit: [PROPOSAL, EXTRA][:limit]),
                             round_state=lambda: state if state is not None else {
                                 'turns': [{'kind': 'QUESTION', 'question_id': 'q1', 'text': CURRENT['question_text']}],
                                 'question_status': {},
                                 'questions': [CURRENT, {'id': 'd1', 'question_text': '부하 시험 기관은 어디인가요?',
                                                         'criterion_key': '성능/검증', 'parent_question_id': 'q1'}]},
                             analysis=lambda: analysis if analysis is not None else {
                                 'evaluation_items': [{'key': 'I1', 'name': '성능', 'points': 20}],
                                 'alignment': [{'id': 'R1', 'requirement': '동시 접속 300명 기준 평균 3초 이내 응답',
                                                'item_key': 'I1', 'status': 'CONTRADICTED', 'reason': '200명 기준뿐',
                                                'rfp_ref': RFP, 'proposal_refs': [PROPOSAL]}]})


def baseline_patch():
    """The fallback (rounds._generate_dynamic) retrieves via retrieve_evidence; keep it offline."""
    return patch.object(rounds, 'retrieve_evidence', lambda ns, text, limit=6: [PROPOSAL])


class ToolLoopTest(unittest.TestCase):
    def setUp(self):
        reset_gateway()

    def test_action_schema_is_strict_shape(self):
        from src.ai_eval.bedrock_gateway import bedrock_schema_subset, validate_bedrock_strict_shape
        schema = A.action_schema(['a', 'b'])
        validate_bedrock_strict_shape(bedrock_schema_subset(schema))
        self.assertEqual(schema['properties']['action']['enum'], ['a', 'b', 'final'])

    def test_limits_from_env_clamp_the_cap_to_four(self):
        with patch.dict(os.environ, {'PTSSAM_AGENT_MAX_TOOL_CALLS': '9', 'PTSSAM_AGENT_TIMEOUT_SEC': 'x'}):
            limits = A.Limits.from_env()
        self.assertEqual((limits.max_tool_calls, limits.timeout_sec), (4, A.DEFAULT_TIMEOUT_SEC))

    def test_tool_results_are_truncated_to_the_budget(self):
        AgentGateway.actions = [act('big', 'x')]
        trace = A.AgentTrace(limits=A.Limits(result_chars=200), deadline=time.perf_counter() + 5)
        observations = A.run_tool_loop(AgentGateway(), trace, task='session_updates', schema_name='ptssam_agent_followup_action',
                                       system_prompt='p', payload={}, tools=[A.Tool('big', 'd', lambda args: 'x' * 5000)])
        self.assertTrue(observations[0]['truncated'])
        self.assertLessEqual(len(observations[0]['result']), 201)
        self.assertEqual(trace.steps[0]['truncated'], True)


class FollowupAgentTest(unittest.TestCase):
    def setUp(self):
        reset_gateway()

    def run_agent(self, src=None, limits=FAST, asked=()):
        with baseline_patch():
            return N.followups_with_agent(request(asked), AgentGateway(), src or sources(), limits)

    def test_happy_path_uses_tool_evidence_and_keeps_the_output_shape(self):
        AgentGateway.actions = [act('search_proposal_evidence', '시험 기관', source_type='PROPOSAL'),
                                act('lookup_rfp_requirements', '응답 시간'), act('check_asked_questions', '시험 기관')]
        additions, summary = self.run_agent()
        self.assertEqual((summary['mode'], summary['tool_calls'], summary['decisions']), ('agent', 3, 4))
        self.assertEqual([step['tool'] for step in summary['steps']],
                         ['search_proposal_evidence', 'lookup_rfp_requirements', 'check_asked_questions'])
        final = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_dynamic_question_batch'][-1]
        self.assertIn(EXTRA['quote'], [e['quote'] for e in final['source_evidence']])          # found by the tool
        self.assertIn('부하 시험 기관은 어디인가요?', final['already_asked_questions'])           # queued, from check tool
        decide = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_agent_followup_action']
        self.assertEqual([p['remaining_tool_calls'] for p in decide], [4, 3, 2, 1])
        self.assertEqual(len(additions), 2)
        for item in additions:   # same shape as rounds._generate_dynamic
            self.assertEqual((item['origin'], item['asker'], item['parent_question_id'], item['item_key']),
                             ('DYNAMIC', 'J2', 'q1', 'I1'))
            self.assertTrue(item['evidence_refs'])
        batch = {'criterion_key': CURRENT['criterion_key'], 'generation_stage': 'DYNAMIC',
                 'questions': [{k: item[k] for k in ('question_text', 'criterion_key', 'purpose', 'attitude', 'expert_roles',
                                                     'priority', 'evidence_refs')} for item in additions]}
        Draft202012Validator(named_contract('dynamicQuestionBatch')).validate(batch)

    def test_direct_final_retrieves_like_the_current_node(self):
        additions, summary = self.run_agent()
        self.assertEqual((summary['mode'], summary['tool_calls']), ('agent', 0))
        self.assertEqual(len(additions), 2)

    def test_cap_of_four_tool_calls_then_fallback(self):
        calls = []
        AgentGateway.actions = [act('search_proposal_evidence', f'q{i}') for i in range(10)]
        src = sources(search=lambda q, st, limit: calls.append(q) or [EXTRA])
        additions, summary = self.run_agent(src)
        self.assertEqual(len(calls), 4)
        self.assertEqual((summary['mode'], summary['fallback_reason'], summary['tool_calls']), ('fallback', 'tool_cap', 4))
        self.assertEqual(len(additions), 2)   # the current implementation answered

    def test_overall_timeout_falls_back(self):
        AgentGateway.action_delay = 0.5
        additions, summary = self.run_agent(limits=A.Limits(timeout_sec=0.2))
        self.assertEqual((summary['mode'], summary['fallback_reason']), ('fallback', 'timeout'))
        self.assertEqual(len(additions), 2)

    def test_slow_tool_hits_the_per_tool_timeout(self):
        AgentGateway.actions = [act('search_proposal_evidence', 'q')]
        src = sources(search=lambda q, st, limit: time.sleep(0.5) or [])
        _, summary = self.run_agent(src, limits=A.Limits(timeout_sec=5, tool_timeout_sec=0.1))
        self.assertEqual(summary['fallback_reason'], 'timeout')
        self.assertIn('error', summary['steps'][0])

    def test_invalid_model_output_falls_back(self):
        AgentGateway.action_error = StructuredOutputError('schema')
        additions, summary = self.run_agent()
        self.assertEqual(summary['fallback_reason'], 'invalid_output')
        self.assertEqual(len(additions), 2)

    def test_invalid_tool_args_fall_back(self):
        AgentGateway.actions = [act('search_proposal_evidence', '', source_type='WEB')]
        _, summary = self.run_agent()
        self.assertEqual(summary['fallback_reason'], 'invalid_args')

    def test_tool_error_falls_back(self):
        AgentGateway.actions = [act('search_proposal_evidence', 'q')]
        src = sources(search=lambda q, st, limit: (_ for _ in ()).throw(RuntimeError('vector db down')))
        additions, summary = self.run_agent(src)
        self.assertEqual((summary['fallback_reason'], summary['steps'][0]['tool']), ('tool_error', 'search_proposal_evidence'))
        self.assertEqual(len(additions), 2)

    def test_invalid_final_output_falls_back(self):
        class Rejecting:   # the agent's final generation fails its quality checks; the fallback's does not
            def __init__(self, gateway):
                pass

            def generate_dynamic_questions(self, **kwargs):
                raise N.QuestionQualityError('ungrounded')
        with patch.object(N, 'QuestionGenerator', Rejecting):
            additions, summary = self.run_agent()
        self.assertEqual(summary['fallback_reason'], 'final_invalid')
        self.assertEqual(len(additions), 2)


class ClaimAgentTest(unittest.TestCase):
    def setUp(self):
        reset_gateway()
        self.thread = {'root': {'id': 'q1', 'question_text': '성능 검증은?'},
                       'entries': [{'kind': 'ANSWER', 'text': '파일럿에서 200명 기준 2.4초였습니다. 500명도 시험했습니다. '
                                                               'ISO 인증도 3건 보유하고 있습니다.'}]}

    def run_agent(self, search=None, limits=FAST):
        with patch.object(RR, 'claim_evidence', lambda ns, sentences: ([dict(PROPOSAL)], [[0] for _ in sentences])):
            return N.claims_with_agent(AgentGateway(), self.thread, 'doc:x',
                                       search or (lambda q, st, limit: [RFP]), limits)

    def test_agent_output_has_the_baseline_shape(self):
        T.FakeGateway.claim_plan = plan
        AgentGateway.actions = [act('open_evidence', ref='0'), act('search_documents', '응답 시간 요구', '2', 'RFP')]
        claims, summary = self.run_agent()
        self.assertEqual((summary['mode'], summary['tool_calls']), ('agent', 2))
        with patch.object(RR, 'claim_evidence', lambda ns, sentences: ([dict(PROPOSAL)], [[0] for _ in sentences])):
            baseline = RR.check_claims_baseline(AgentGateway(), self.thread, 'doc:x')
        self.assertEqual([set(c) for c in claims], [set(c) for c in baseline])
        self.assertEqual([c['verdict'] for c in claims], [c['verdict'] for c in baseline])
        final = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_round_claim_check'][0]
        self.assertEqual([e['n'] for e in final['sentences'][2]['evidence']], [0, 1])       # RFP passage attached
        self.assertEqual(final['sentences'][0]['evidence'][0]['quote'], PROPOSAL['quote'])  # full quote in final
        decide = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_agent_claim_action'][0]
        self.assertLessEqual(len(decide['sentences'][0]['evidence'][0]['quote']), N.DECIDE_QUOTE_CHARS)

    def test_bad_ref_and_tool_errors_fall_back_to_the_baseline(self):
        T.FakeGateway.claim_plan = plan
        AgentGateway.actions = [act('open_evidence', ref='7')]
        claims, summary = self.run_agent()
        self.assertEqual(summary['fallback_reason'], 'invalid_args')
        self.assertEqual(len(claims), 3)
        reset_gateway()
        T.FakeGateway.claim_plan = plan
        AgentGateway.actions = [act('search_documents', 'q', '0')]
        claims, summary = self.run_agent(search=lambda q, st, limit: 1 / 0)
        self.assertEqual((summary['fallback_reason'], len(claims)), ('tool_error', 3))

    def test_flag_dispatch(self):
        with patch.object(RR, 'check_claims_baseline', return_value=['baseline']) as base, \
                patch.object(N, 'claims_with_agent', return_value=(['agent'], {})) as agent:
            self.assertEqual(RR.check_claims(None, self.thread, 'ns'), ['baseline'])
            with patch.dict(os.environ, {'PTSSAM_AGENT_CLAIM_CHECK': 'on'}):
                self.assertEqual(RR.check_claims(None, self.thread, 'ns'), ['agent'])
        self.assertEqual((base.call_count, agent.call_count), (1, 1))


class RoundIntegrationTest(T.RoundApiTest):
    def setUp(self):
        super().setUp()
        reset_gateway()
        self.gateway_patch = patch.object(rounds, 'configured_gateway', AgentGateway)
        self.gateway_patch.start()
        self.addCleanup(self.gateway_patch.stop)

    def incomplete_round(self):
        T.FakeGateway.status_by_question = {'q1': 'incomplete'}
        started = self.start()
        self.answer(started['round_id'], started['turn']['turn_id'])
        self.settle()
        state = rounds.get_round(started['round_id'], self.owner)['state']
        return started['round_id'], [q for q in state['questions'] if q.get('origin') == 'DYNAMIC']

    def flow_steps(self, rid):
        with dbconn.connect(os.environ['PTSSAM_LAB_DB_PATH']) as db:
            return db.execute("SELECT step, status, output_json FROM lab_flow_steps WHERE round_id=? AND step LIKE '%:agent'",
                              (rid,)).fetchall()

    def test_flag_off_never_touches_the_agent(self):
        with patch.object(N, 'followups_with_agent', side_effect=AssertionError('agent must not run')):
            rid, queued = self.incomplete_round()
        self.assertEqual(len(queued), 2)
        self.assertFalse([c for c in T.FakeGateway.calls if c.startswith('ptssam_agent_')])
        self.assertEqual(self.flow_steps(rid), [])

    def test_flag_on_runs_the_agent_and_traces_its_steps(self):
        AgentGateway.actions = [act('search_proposal_evidence', '근거 수치', source_type='PROPOSAL'),
                                act('check_asked_questions', '근거 수치')]
        with patch.dict(os.environ, {'PTSSAM_AGENT_FOLLOWUP': 'on'}):
            rid, queued = self.incomplete_round()
        self.assertEqual(len(queued), 2)
        self.assertEqual(T.FakeGateway.calls.count('ptssam_agent_followup_action'), 3)
        steps = self.flow_steps(rid)
        self.assertEqual([(s[0], s[1]) for s in steps], [('followup_generation:agent', 'OK')])
        output = json.loads(steps[0][2])
        self.assertEqual((output['mode'], output['tool_calls']), ('agent', 2))

    def test_flag_on_fallback_is_recorded(self):
        AgentGateway.action_error = StructuredOutputError('bad')
        with patch.dict(os.environ, {'PTSSAM_AGENT_FOLLOWUP': 'on'}):
            rid, queued = self.incomplete_round()
        self.assertEqual(len(queued), 2)
        (step, status, output), = self.flow_steps(rid)
        self.assertEqual((step, status, json.loads(output)['fallback_reason']),
                         ('followup_generation:agent', 'ERROR', 'invalid_output'))


class HarnessTest(unittest.TestCase):
    def setUp(self):
        reset_gateway()

    def test_harness_runs_on_a_fake_gateway(self):
        T.FakeGateway.claim_plan = plan
        cases = ab_agents.load_cases(ab_agents.DEFAULT_FIXTURES)
        self.assertTrue({'followup', 'claim'} <= {case['kind'] for case in cases})

        def script(payload):   # one search, then final
            if payload['observations']:
                return act('final')
            if 'sentences' in payload:
                return act('search_documents', payload['sentences'][0]['text'], '0', 'PROPOSAL')
            return act('search_proposal_evidence', ' '.join(payload['missing_points']), source_type='PROPOSAL')
        AgentGateway.actions = [script] * 50
        with tempfile.TemporaryDirectory() as tmp:
            result = ab_agents.run_ab(cases, AgentGateway(), out_dir=tmp, limits=FAST)
            files = sorted(os.listdir(tmp))
            self.assertEqual(len(files), 2)
            markdown = open(os.path.join(tmp, [f for f in files if f.endswith('.md')][0]), encoding='utf-8').read()
        self.assertIn('fallback', markdown)
        for kind in ('followup', 'claim'):
            off, on = result['summary'][kind]['off'], result['summary'][kind]['on']
            self.assertEqual(off['schema_valid_rate'], 1.0)
            self.assertEqual(on['schema_valid_rate'], 1.0)
            self.assertEqual(on['fallback_rate'], 0.0)
            self.assertGreater(on['tool_calls_mean'], 0)
            self.assertEqual(off['tool_calls_mean'], 0)
            self.assertIn('latency_ms_p50', on)
        self.assertIn('duplicate_rate', result['summary']['followup']['on'])
        self.assertIn('grounded_ratio', result['summary']['claim']['on'])
        self.assertEqual(len(result['cases']), len(cases))
        self.assertTrue(all({'off', 'on'} <= set(case) for case in result['cases']))


def load_tests(loader, tests, pattern):
    # RoundIntegrationTest reuses RoundApiTest's fixtures only; the inherited round tests already run in test_rounds.
    suite = unittest.TestSuite()
    for case in (ToolLoopTest, FollowupAgentTest, ClaimAgentTest, HarnessTest):
        suite.addTests(loader.loadTestsFromTestCase(case))
    for name in loader.getTestCaseNames(RoundIntegrationTest):
        if name in RoundIntegrationTest.__dict__:
            suite.addTest(RoundIntegrationTest(name))
    return suite


if __name__ == '__main__':
    unittest.main()
