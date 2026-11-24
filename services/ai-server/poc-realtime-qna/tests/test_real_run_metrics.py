"""tools/measure/real_run_metrics.py — 실측 지표 추출(LLM 호출 없음)."""
from __future__ import annotations

import importlib.util
import sqlite3
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    'real_run_metrics', Path(__file__).resolve().parents[1] / 'tools' / 'measure' / 'real_run_metrics.py')
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)


def _analysis(fallback_judges=(), per_judge=10, removed=3, missing=1):
    agents = {'composer_panel': {'mode': 'agent', 'tool_calls': 2}, 'composer_prioritize': {'mode': 'agent', 'tool_calls': 0}}
    for i in range(1, 6):
        agents[f'judge_agent:J{i}'] = {'mode': 'fallback' if f'J{i}' in fallback_judges else 'agent', 'tool_calls': 5 if i == 1 else 2,
                                       'fallback_reason': 'error' if f'J{i}' in fallback_judges else None}
    questions = [{'id': f'{j}-{n}', 'category': {'key': f'J{j}'}, 'expected_qa': n < 2}
                 for j in range(1, 6) for n in range(per_judge if j > 1 else 6)]
    return {'pipeline': 'agents', 'agents': agents, 'questions': questions,
            'dedupe': {'before': len(questions) + removed, 'after': len(questions), 'removed': removed},
            'crosswalk': [{'status': 'MISSING'}] * missing + [{'status': 'COVERED'}] * 4,
            'stage_timings_sec': {'total': 312.5}}


class MetricsTest(unittest.TestCase):
    def test_analysis_metrics(self):
        a = M.analysis_metrics(_analysis(fallback_judges=('J3',)))
        self.assertEqual(a['fallback_steps'], ['judge_agent:J3'])
        self.assertAlmostEqual(a['fallback_rate'], round(1 / 7, 3))
        self.assertEqual(a['questions_by_judge']['J1'], 6)
        self.assertEqual(a['judges_under_8'], ['J1'])
        self.assertEqual(a['expected_qa_total'], 10)
        self.assertEqual(a['dedupe_removed'], 3)
        self.assertTrue(a['agent_steps']['judge_agent:J1']['cap_hit'])
        self.assertEqual(a['crosswalk_status'], {'MISSING': 1, 'COVERED': 4})

    def test_verdicts(self):
        good = {'analysis': M.analysis_metrics(_analysis(per_judge=10)), 'analysis_calls': {'cost_usd': 0.4}}
        good['analysis']['judges_under_8'] = []
        self.assertIn('위반 없음', M.verdicts(good)[0])
        bad = {'analysis': M.analysis_metrics(_analysis(fallback_judges=('J2', 'J3'), per_judge=5, removed=20, missing=6)),
               'analysis_calls': {'cost_usd': 1.4},
               'round': {'judged_turns': 5, 'question_update_fallbacks': 2, 'judgment_latency_p50_sec': 25.0}}
        text = ' '.join(M.verdicts(bad))
        for needle in ('대체율', '8개 미만', '중복 제거', 'MISSING', '$1.4', '판정 p50', '1/5'):
            self.assertIn(needle, text)

    def test_round_metrics(self):
        state = {'turns': [{'judgment_status': 'done', 'judgment': {'update_status': 'complete'},
                            'question_update': {'mode': 'agent', 'tool_calls': 1, 'latency_ms': 8000}},
                           {'judgment_status': 'done', 'judgment': {'update_status': 'incomplete'},
                            'question_update': {'mode': 'fallback', 'tool_calls': 0, 'latency_ms': 12000}},
                           {'judgment_status': 'pending'}],
                 'agent_followups': {'t2': [{}, {}]}, 'priority_updates': [{}]}
        r = M.round_metrics(state)
        self.assertEqual((r['judged_turns'], r['question_update_fallbacks'], r['followups_added']), (2, 1, 2))
        self.assertEqual(r['judgment_latency_p50_sec'], 10.0)

    def test_call_metrics_and_cost(self):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE lab_ai_logs (task, model, status, latency_ms, input_tokens, output_tokens, project_id, round_id)')
        db.executemany('INSERT INTO lab_ai_logs VALUES (?,?,?,?,?,?,?,?)', [
            ('initial_questions', 'terra', 'OK', 900, 1_000_000, 100_000, 'p1', None),
            ('session_updates', 'luna', 'ERROR', 400, 10_000, 1_000, 'p1', 'r1')])
        c = M.call_metrics(db, project_id='p1', prices={'terra': (2.0, 8.0), 'luna': (0.5, 2.0)})
        self.assertEqual((c['calls'], c['errors']), (2, 1))
        self.assertAlmostEqual(c['cost_usd'], 2.0 + 0.8 + 0.005 + 0.002, places=4)
        self.assertIsNone(M.call_metrics(db, project_id='p1', prices={'terra': (1, 1)})['cost_usd'])
        self.assertEqual(M.call_metrics(db, round_id='r1')['calls'], 1)

    def test_markdown_row(self):
        m = {'project_id': 'p1', 'title': 'MBTA', 'collected_at': 'now',
             'analysis': M.analysis_metrics(_analysis()), 'analysis_calls': {'calls': 30, 'cost_usd': 0.5}}
        m['verdicts'] = M.verdicts(m)
        md = M.markdown(m)
        self.assertIn('| p1 |', md)
        self.assertIn('판단 규칙 결과', md)


if __name__ == '__main__':
    unittest.main()
