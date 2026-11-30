"""Unit tests for the 11/26 verification scripts (tools/verify/*.py) — fake data only, no LLM, no network."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

VERIFY = Path(__file__).resolve().parents[1]          # tools/verify
ROOT = Path(__file__).resolve().parents[3]            # poc-realtime-qna
sys.path.insert(0, str(VERIFY))
common = importlib.import_module('_qa_common')
cost = importlib.import_module('cost_report')
judg = importlib.import_module('eval_judgment')
cite = importlib.import_module('check_citations')
lat = importlib.import_module('latency_report')
agree = importlib.import_module('report_agreement')


class CommonTest(unittest.TestCase):
    def test_percentile(self):
        self.assertIsNone(common.percentile([], 50))
        self.assertEqual(common.percentile([3], 95), 3.0)
        self.assertEqual(common.percentile([1, 2, 3, 4], 50), 2.5)
        self.assertAlmostEqual(common.percentile(range(1, 101), 95), 95.05)

    def test_normalize_ignores_spacing_and_quotes(self):
        self.assertEqual(common.normalize_text('“동시 접속 300명,” 기준'), common.normalize_text('동시접속300명 기준'))


class CostTest(unittest.TestCase):
    def test_summarize_prices_and_unknowns(self):
        prices = cost.load_prices(None)
        rows = [{'model': 'gpt-6.1-terra', 'purpose': 'report_judge_scoring:J1', 'input_tokens': 1_000_000, 'output_tokens': 100_000},
                {'model': 'gpt-6-luna', 'purpose': 'answer_judgment', 'input_tokens': 2_000_000, 'output_tokens': 0},
                {'model': 'mystery', 'purpose': 'x', 'input_tokens': 10, 'output_tokens': 10},
                {'model': 'gpt-6-luna', 'purpose': 'answer_judgment', 'input_tokens': None, 'output_tokens': None}]
        s = cost.summarize(rows, prices, tts_chars=5000)
        self.assertAlmostEqual(s['llm_usd'], 1.0 + 0.5 + 0.2)
        self.assertEqual(s['unknown_models'], ['mystery'])
        self.assertEqual(s['null_token_rows'], 1)
        self.assertIsNone(s['tts_usd'])                       # no confirmed TTS price → unknown, not 0
        self.assertEqual(s['by_purpose']['report_judge_scoring']['calls'], 1)

    def test_tts_price_from_file(self):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as handle:
            json.dump({'tts_per_1m_chars': 12.0}, handle)
        try:
            s = cost.summarize([], cost.load_prices(handle.name), tts_chars=1_000_000)
            self.assertEqual(s['tts_usd'], 12.0)
            self.assertEqual(s['total_usd'], 12.0)
        finally:
            os.unlink(handle.name)


def _state():
    return {'questions': [{'id': 'q9', 'purpose': '허용 기준의 근거 확인'}],
            'turns': [
                {'id': 't1', 'kind': 'QUESTION', 'question_id': 'q1', 'parent_turn_id': None, 'answer': {'transcript': 'a'},
                 'judgment': {'status': 'complete', 'satisfied_points': ['x'], 'missing_points': []}},
                {'id': 't2', 'kind': 'QUESTION', 'question_id': 'q2', 'parent_turn_id': None, 'answer': {'transcript': 'b'},
                 'judgment': {'status': 'incomplete', 'satisfied_points': [], 'missing_points': ['허용 기준']}},
                {'id': 't3', 'kind': 'QUESTION', 'question_id': 'q3', 'parent_turn_id': None, 'answer': {'transcript': 'c'},
                 'judgment': {'status': 'incomplete', 'satisfied_points': ['p'], 'missing_points': ['근거']}},
                {'id': 't4', 'kind': 'FOLLOWUP', 'question_id': 'q9', 'parent_turn_id': 't2', 'text': '허용 기준은 무엇입니까?',
                 'answer': None, 'judgment': None}]}


class JudgmentTest(unittest.TestCase):
    def test_grade_mapping_d4(self):
        self.assertEqual(judg.grade_of({'status': 'complete'}), 'BLUE')
        self.assertEqual(judg.grade_of({'status': 'incomplete', 'satisfied_points': ['a']}), 'YELLOW')
        self.assertEqual(judg.grade_of({'status': 'incomplete', 'satisfied_points': []}), 'RED')
        self.assertEqual(judg.grade_of({'status': 'unclassified'}), 'YELLOW')
        self.assertIsNone(judg.grade_of(None))

    def test_kappa(self):
        self.assertEqual(judg.cohen_kappa(['a', 'b', 'a', 'b'], ['a', 'b', 'a', 'b']), 1.0)
        self.assertIsNone(judg.cohen_kappa(['a'], ['']))
        self.assertLess(judg.cohen_kappa(['a', 'a', 'b', 'b'], ['a', 'b', 'a', 'b']), 0.5)

    def test_evaluate_against_labels(self):
        labels = [{'round_id': 'r1', 'answer_seq': '1', 'quality': 'good', 'expected_status': 'complete', 'expected_grade': ''},
                  {'round_id': 'r1', 'answer_seq': '2', 'quality': 'bad', 'expected_status': 'incomplete', 'expected_grade': 'RED',
                   'expected_purpose': '근거 요구'},
                  {'round_id': 'r1', 'answer_seq': '3', 'quality': 'partial', 'expected_status': 'complete', 'expected_grade': 'BLUE'},
                  {'round_id': 'gone', 'answer_seq': '1', 'expected_status': 'complete'}]
        report = judg.evaluate(labels, lambda rid: {'state': _state()} if rid == 'r1' else None)
        s = report['summary']
        self.assertEqual(s['missing_rounds'], ['gone'])
        self.assertAlmostEqual(s['status_agreement'], 2 / 3, places=3)
        self.assertAlmostEqual(s['grade_agreement'], 2 / 3, places=3)     # t3 is YELLOW, label BLUE
        self.assertEqual(s['followup_after_incomplete'], 0.5)              # t2 got one, t3 did not
        bad = next(i for i in report['items'] if i['answer_seq'] == 2)
        self.assertEqual(bad['followup_purpose'], '허용 기준의 근거 확인')
        self.assertEqual(s['confusion']['complete']['incomplete'], 1)

    def test_markdown_renders(self):
        report = judg.evaluate([{'round_id': 'r1', 'answer_seq': '1', 'expected_status': 'complete'}], lambda rid: {'state': _state()})
        self.assertIn('G4', judg.markdown(report, {'calls': 0, 'errors': 0, 'rate': None, 'reasons': {}}))


class CitationTest(unittest.TestCase):
    corpus = {'f-prop': [{'locator': 'page:43:part:1', 'norm': common.normalize_text('파일럿 테스트에서 동시 접속 200명 기준 평균 응답 시간 2.4초를 기록하였다.')}],
              'f-rfp': [{'locator': 'page:15', 'norm': common.normalize_text('챗봇 응답 시간은 동시 접속 300명 기준 평균 3초 이내여야 한다.')}]}

    def test_statuses(self):
        doc = {'questions': [
            {'evidence_refs': [{'file_id': 'f-prop', 'locator': 'page:43', 'quote': '동시 접속 200명 기준 평균 응답 시간 2.4초'}]},
            {'evidence_refs': [{'file_id': 'f-prop', 'locator': 'page:43', 'quote': '동시 접속 300명 기준 평균 3초'}]},   # in RFP, not proposal
            {'evidence_refs': [{'file_id': 'f-rfp', 'locator': 'page:15', 'quote': '동시 접속 500명 기준'}]},
            {'evidence_refs': [{'fileId': 'f-rfp', 'locator': 'page:99', 'quote': '응답 시간은 동시 접속 300명'}]},
            {'evidence_refs': [{'file_id': 'f-x', 'locator': 'p.1', 'quote': '아무 문장이나 길게'}]}]}
        report = cite.check(doc, self.corpus)
        statuses = [r['status'] for r in report['results']]
        self.assertEqual(statuses, ['ok', 'found_in_other_file', 'not_found', 'ok', 'file_not_in_corpus'])
        self.assertEqual(report['results'][0]['locator_ok'], True)          # page:43 matches page:43:part:1
        self.assertEqual(report['results'][3]['locator_ok'], False)
        self.assertEqual(report['real_rate'], 0.5)

    def test_fixture_corpus_loads(self):
        corpus = cite.load_corpus(None, str(ROOT / 'tests' / 'fixtures' / 'ab_agents_cases.json'))
        cases = json.loads((ROOT / 'tests' / 'fixtures' / 'ab_agents_cases.json').read_text(encoding='utf-8'))
        report = cite.check(cases['cases'], corpus)                # the fixture's own evidence_refs are all real
        self.assertGreater(report['checked'], 0)
        self.assertEqual(report['real_rate'], 1.0)


class LatencyTest(unittest.TestCase):
    def test_segments_and_g2(self):
        turns = {f't{i}': {'speech_end': 0, 'vad_end': 900, 'answer_sent': 950, 'next_question': 1000,
                           'tts_first_byte': 1000 + 100 * i, 'play_start': 1300 + 100 * i} for i in range(1, 11)}
        seg = lat.segments(turns)
        g2 = seg['G2 VAD 끝 → 첫 음성 바이트']
        self.assertEqual(g2['n'], 10)
        self.assertTrue(g2['pass'])
        self.assertAlmostEqual(g2['p50'], 0.65)
        self.assertFalse(seg['무음 대기 + VAD 판정']['pass'])           # 0.9s > 0.8s budget

    def test_load_events_first_occurrence(self):
        with tempfile.NamedTemporaryFile('w', suffix='.jsonl', delete=False, encoding='utf-8') as handle:
            handle.write('{"turn":"t1","event":"vad_end","t":100}\n# comment\n{"turn":"t1","event":"vad_end","t":500}\n'
                         '{"turn":"t1","event":"tts_first_byte","t":2600}\n')
        try:
            turns = lat.load_events(handle.name)
            self.assertEqual(turns['t1']['vad_end'], 100)
            self.assertFalse(lat.segments(turns)['G2 VAD 끝 → 첫 음성 바이트']['pass'])   # 2.5s
        finally:
            os.unlink(handle.name)


class AgreementTest(unittest.TestCase):
    ind = ('accuracy', 'logic', 'persuasion', 'attitude')

    def _scored(self, base):
        return {'scores': {i: {'by_judge': {'J1': base, 'J2': base + 1, 'J3': base}} for i in self.ind},
                'avg': {i: base for i in self.ind}}

    def test_compare(self):
        c = agree.compare(self._scored(5), self._scored(6), self.ind)
        self.assertEqual(c['pairs'], 12)
        self.assertEqual(c['exact'], 0)
        self.assertEqual(c['within1'], 12)
        self.assertEqual(c['identical_indicators'], 0)

    def test_expectations(self):
        rows = [{'round_id': 'r', 'question_no': 1, 'a': {'avg': {'accuracy': 9, 'logic': 9, 'persuasion': 8, 'attitude': 9}}},
                {'round_id': 'r', 'question_no': 2, 'a': {'avg': {'accuracy': 2, 'logic': 5, 'persuasion': 4, 'attitude': 5}}}]
        labels = {('r', 1): {'expected_min': '8', 'expected_max': '10', 'quality': 'good'},
                  ('r', 2): {'expected_min': '1', 'expected_max': '4', 'quality': 'bad', 'low_indicator': 'accuracy'}}
        e = agree.evaluate_expectations(rows, labels, self.ind)
        self.assertEqual(e['range_hit_rate'], 1.0)
        self.assertEqual(e['low_indicator_rate'], 1.0)
        self.assertGreaterEqual(e['good_minus_bad'], 3)


if __name__ == '__main__':
    unittest.main()
