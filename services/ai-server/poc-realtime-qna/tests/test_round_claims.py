"""RAG claim verification in report scoring and RFP-vs-proposal gap questions (fakes only, no OpenAI)."""
import copy
import json
import os
import unittest
from unittest.mock import patch

from src.ai_eval import round_reports as RR
from src.ai_eval.local_vector_store import LocalVectorStore
from tests import test_rounds as T

PROPOSAL = {'file_id': 'file-prop', 'source_type': 'PROPOSAL', 'locator': 'p.43', 'section': '3.5 성능 검증',
            'quote': '파일럿 테스트에서 동시 접속 200명 기준 평균 응답 시간 2.4초를 기록하였다.'}
RFP = {'file_id': 'file-rfp', 'source_type': 'RFP', 'locator': 'p.15', 'section': '4.5 성능 요구사항',
       'quote': '챗봇 응답 시간은 동시 접속 300명 기준 평균 3초 이내여야 한다.'}


class ClaimGuardTest(unittest.TestCase):
    def test_sentences_drop_fillers_and_fragments(self):
        sentences = RR.claim_sentences(['네. 파일럿은 200명 기준 2.4초였습니다 음 300명도 문제없다고 봅니다', '어'])
        self.assertEqual(sentences, ['파일럿은 200명 기준 2.4초였습니다', '음 300명도 문제없다고 봅니다'])

    def test_guards(self):
        evidence = [PROPOSAL, RFP]
        claims = RR.verify_claims([
            {'sentence_index': 0, 'claim': '파일럿 200명 기준 2.4초', 'verdict': 'SUPPORTED', 'evidence_index': 0, 'reason': '일치'},
            {'sentence_index': 1, 'claim': '파일럿 300명 기준 2.4초', 'verdict': 'SUPPORTED', 'evidence_index': 0, 'reason': '일치'},
            {'sentence_index': 2, 'claim': '서버 10대 증설', 'verdict': 'CONTRADICTED', 'evidence_index': -1, 'reason': '다름'},
            {'sentence_index': 3, 'claim': '정답률 87%', 'verdict': 'SUPPORTED', 'evidence_index': 9, 'reason': '일치'},
            {'sentence_index': 4, 'claim': '응답 3초 이내 요구', 'verdict': 'CONTRADICTED', 'evidence_index': 1, 'reason': '다름'},
        ] + [{'sentence_index': 5, 'claim': f'주장 {i}', 'verdict': 'NOT_FOUND', 'evidence_index': -1, 'reason': ''}
             for i in range(6)], evidence)
        self.assertEqual(len(claims), RR.MAX_CLAIMS)
        self.assertEqual([c['verdict'] for c in claims[:5]], ['SUPPORTED', 'UNCLEAR', 'NOT_FOUND', 'UNCLEAR', 'CONTRADICTED'])
        self.assertEqual(claims[0]['evidence'], PROPOSAL)
        self.assertIsNone(claims[2]['evidence'])
        self.assertEqual(RR.claim_summary(claims), {'supported': 1, 'contradicted': 1, 'not_found': 4, 'unclear': 2})


def plan(payload):
    """Fake fact-checker: first sentence supported by the PROPOSAL passage, second contradicted, third not found."""
    def find(source):
        for sentence in payload['sentences']:
            for item in sentence['evidence']:
                if item['source_type'] == source:
                    return item['n']
        return -1
    return [{'sentence_index': 0, 'claim': '파일럿 200명 기준 2.4초', 'verdict': 'SUPPORTED', 'evidence_index': find('PROPOSAL'),
             'reason': '제안서와 일치'},
            {'sentence_index': 1, 'claim': '파일럿 500명 기준', 'verdict': 'CONTRADICTED', 'evidence_index': find('PROPOSAL'),
             'reason': '제안서는 200명 기준'},
            {'sentence_index': 2, 'claim': 'ISO 인증 3건 보유', 'verdict': 'NOT_FOUND', 'evidence_index': -1, 'reason': '근거 없음'}]


def gap_analysis():
    analysis = T.make_analysis()
    analysis['doc_namespace'] = 'doc:claims'
    q1 = analysis['questions'][0]
    q1['origin'] = 'GAP'
    q1['gap'] = {'id': 'G1', 'status': 'CONTRADICTED', 'requirement': '동시 접속 300명 기준 평균 3초 이내 응답',
                 'rfp_ref': RFP, 'proposal_refs': [PROPOSAL], 'reason': '제안서 성능 검증은 200명 기준뿐', 'severity': 'HIGH'}
    return analysis


class ClaimAndGapReportTest(T.RoundApiTest):
    def setUp(self):
        super().setUp()
        self.project_id = self.make_project(gap_analysis())
        with RR.R._db() as db:   # the fixture file row belongs to the first project; move it to this one
            db.execute('UPDATE lab_project_files SET project_id=? WHERE id=?', (self.project_id, 'file-rfp'))
        store = LocalVectorStore(os.environ['PTSSAM_VECTOR_DB_PATH'], namespace='doc:claims', model_id='fake-embed', dimensions=64)
        store.upsert_many([('p', T.FakeProvider().embed([PROPOSAL['quote']])[0].vector, PROPOSAL),
                           ('r', T.FakeProvider().embed([RFP['quote']])[0].vector, RFP)])

    def run_one(self, text):
        started = self.start()
        rid = started['round_id']
        self.answer(rid, started['turn']['turn_id'], text=text)
        self.settle()
        self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
        report = self.a.get(f'/api/rounds/{rid}/report')
        self.assertEqual(report.status_code, 200, report.text)
        return rid, report.json()

    def test_claims_reach_judges_coaching_audit_and_report(self):
        T.FakeGateway.claim_plan = plan
        _, report = self.run_one('파일럿은 200명 기준 2.4초였습니다. 사실 500명으로 시험했습니다. ISO 인증도 3건 보유하고 있습니다.')
        sent = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_round_claim_check'][0]
        self.assertEqual(len(sent['sentences']), 3)
        self.assertTrue(all(item['source_type'] in ('PROPOSAL', 'RFP') for s in sent['sentences'] for item in s['evidence']))
        judges = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_round_judge_scores']
        self.assertEqual(len(judges), 5)
        for payload in judges:
            self.assertEqual([c['verdict'] for c in payload['claim_checks']], ['SUPPORTED', 'CONTRADICTED', 'NOT_FOUND'])
            self.assertEqual(payload['known_gap']['requirement'], '동시 접속 300명 기준 평균 3초 이내 응답')
        coaching = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_round_coaching'][0]
        audit = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_round_coaching_audit'][0]
        self.assertEqual(len(coaching['claim_checks']), 3)
        self.assertEqual(coaching['known_gap']['status'], 'CONTRADICTED')
        self.assertEqual(len(audit['claim_checks']), 3)
        question = report['questions'][0]
        self.assertEqual([c['verdict'] for c in question['claim_checks']], ['SUPPORTED', 'CONTRADICTED', 'NOT_FOUND'])
        self.assertEqual(set(question['claim_checks'][0]['evidence']), {'file_id', 'file_name', 'locator', 'section', 'quote'})
        self.assertEqual(question['claim_checks'][0]['evidence']['section'], '3.5 성능 검증')
        self.assertIsNone(question['claim_checks'][2]['evidence'])
        self.assertEqual(question['claim_summary'], {'supported': 1, 'contradicted': 1, 'not_found': 1, 'unclear': 0})
        self.assertEqual(report['claim_summary'], {'supported': 1, 'contradicted': 1, 'not_found': 1, 'unclear': 0})
        # Gap side-by-side for the UI and the round summary (accuracy 3 + a contradiction → unresolved).
        self.assertEqual(question['gap']['requirement'], '동시 접속 300명 기준 평균 3초 이내 응답')
        self.assertEqual((question['gap']['rfp']['file_name'], question['gap']['rfp']['locator']), ('RFP_원문.pdf', 'p.15'))
        self.assertEqual(question['gap']['proposal'][0]['section'], '3.5 성능 검증')
        self.assertEqual(report['gap_summary'], {'asked': 1, 'resolved': 0, 'unresolved': 1})
        self.assertEqual(len(report['gap_findings']), 1)
        self.assertIn('해명 부족', report['gap_findings'][0])
        self.assertIn('원문과 다른 주장 1건', report['gap_findings'][0])
        self.assertRegex(report['gap_findings'][0], r'\(정확성 \d+,')       # integer score in the text, no decimals

    def test_gap_resolved_when_accurate_and_no_contradiction(self):
        T.FakeGateway.scores = {'accuracy': 7, 'logic': 8, 'persuasion': 8, 'attitude': 8}
        _, report = self.run_one('불일치를 인정합니다. 300명 기준은 착수 후 부하 시험으로 확인하겠습니다.')
        self.assertEqual(report['gap_summary'], {'asked': 1, 'resolved': 1, 'unresolved': 0})
        self.assertIn('해명됨', report['gap_findings'][0])

    def test_gap_is_spelled_out_for_the_in_session_judgment(self):
        self.run_one('파일럿은 200명 기준이었습니다.')
        judged = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_answer_judgment'][0]
        self.assertIn('RFP-제안서 불일치', judged['question_text'])
        self.assertIn('동시 접속 300명 기준 평균 3초 이내 응답', judged['question_text'])
        self.assertIn(RR.R.evidence4([RFP])[0], judged['source_evidence'])

    def test_claim_check_failure_never_fails_the_report(self):
        def broken(payload):
            raise RuntimeError('fact checker down')
        T.FakeGateway.claim_plan = broken
        with self.assertLogs('ptssam.round_reports', level='WARNING') as logs:
            _, report = self.run_one('파일럿은 200명 기준 2.4초였습니다.')
        self.assertTrue(any('claim check failed' in line for line in logs.output))
        self.assertEqual(report['questions'][0]['claim_checks'], [])
        self.assertEqual(report['claim_summary'], {'supported': 0, 'contradicted': 0, 'not_found': 0, 'unclear': 0})
        judges = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_round_judge_scores']
        self.assertTrue(judges and all(p['claim_checks'] == [] for p in judges))


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(ClaimGuardTest))
    for name in ('test_claims_reach_judges_coaching_audit_and_report', 'test_gap_resolved_when_accurate_and_no_contradiction',
                 'test_gap_is_spelled_out_for_the_in_session_judgment', 'test_claim_check_failure_never_fails_the_report'):
        suite.addTest(ClaimAndGapReportTest(name))
    return suite


if __name__ == '__main__':
    unittest.main()
