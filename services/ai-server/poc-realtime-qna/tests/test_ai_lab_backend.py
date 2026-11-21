import os
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from src.ai_eval import lab_backend as lab


class FakeProvider:
    model_id = 'BAAI/bge-m3'
    dimensions = 2
    def embed(self, texts):
        return [SimpleNamespace(vector=(1.0, 0.0)) for _ in texts]


class FakeVectors:
    stores = {}
    def __new__(cls, *, namespace, **kwargs):
        # One shared store per namespace, like a real persistent DB.
        if namespace not in cls.stores:
            store = super().__new__(cls)
            store.rows = []
            cls.stores[namespace] = store
        return cls.stores[namespace]
    def __init__(self, **kwargs):
        pass
    def upsert_many(self, rows):
        for vector_id, vector, metadata in rows:
            self.rows.append({'vector_id': vector_id, 'score': 1.0, 'metadata': metadata})
    def count(self):
        return len(self.rows)
    def query(self, *, vector, filters, limit):
        return self.rows[:limit]


class FakeGenerator:
    def __init__(self, gateway):
        pass
    def generate_initial_25(self, **kwargs):
        evidence = kwargs['evidence'][0].as_dict()
        questions = [{'question_text': f'질문 {i}', 'criterion_key': f'key-{i}',
                      'evidence_refs': [evidence], 'priority': 1} for i in range(25)]
        return SimpleNamespace(data={'questions': questions}, model_id='fake')


class FakeWorkflow:
    def __init__(self, gateway):
        pass
    def judge_answer(self, **kwargs):
        return ({'status': 'complete', 'criterion_key': kwargs['criterion_key'],
                 'missing_points': [], 'rationale': '충족'}, {'model_id': 'fake'})
    def verify_similarity_candidate(self, **kwargs):
        same = kwargs['candidate_question_id'] == FakeWorkflow.same_id
        return ({'candidate_question_id': kwargs['candidate_question_id'], 'cosine_similarity': kwargs['cosine_similarity'],
                 'semantic_relation': 'same_criterion' if same else 'different_criterion',
                 'propagate_status': same, 'reason': '테스트'}, {'model_id': 'fake'})
    same_id = None


class LabBackendTest(unittest.TestCase):
    def setUp(self):
        # Keep test sessions out of the real ~/.local/share/ptssam/ai-lab.sqlite3.
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_prepare_and_answer_with_explicit_fake_providers(self):
        files = [('rfp.txt', 'RFP', b'requirement'), ('proposal.txt', 'PROPOSAL', b'proposal'),
                 ('qa.txt', 'EXPECTED_QA', 'Q1. 계획은 무엇인가요?\nA: 계획입니다.'.encode())]
        with patch.object(lab, 'configured_gateway', return_value=object()), \
             patch.object(lab, 'configured_embedding_provider', FakeProvider), \
             patch.object(lab, 'open_vector_store', FakeVectors), \
             patch.object(lab, 'QuestionGenerator', FakeGenerator), \
             patch.object(lab, 'SessionDecisionWorkflow', FakeWorkflow):
            prepared = lab._prepare(files)
            self.assertEqual(prepared['question_count'], 25)
            result = lab._answer(lab.AnswerBody(session_id=prepared['session_id'], transcript='답변입니다'))
            self.assertEqual(result['judgment']['status'], 'complete')
            self.assertNotEqual(result['question']['id'], prepared['question']['id'])
            self.assertEqual(result['failed_attempt_count'], 0)
            snapshot = lab._session_snapshot(prepared['session_id'])
            self.assertEqual(snapshot['answered_count'], 1)
            self.assertEqual(snapshot['history'][0]['transcript'], '답변입니다')
            self.assertFalse(snapshot['report_available'])
            ended = lab._session_snapshot(prepared['session_id'], end=True)
            self.assertTrue(ended['ended'])
            self.assertIsNone(ended['question'])
            with self.assertRaises(ValueError):
                lab._answer(lab.AnswerBody(session_id=prepared['session_id'], transcript='추가 답변'))
            lab._sessions.pop(prepared['session_id'], None)

    def test_requires_explicit_question_markers(self):
        self.assertEqual(lab.parse_qas('질문이 없는 자료'), [])
        self.assertEqual(lab.parse_qas('Q1. 첫 질문\nA: 답변'), [('첫 질문', '답변')])

    def test_complete_answer_propagates_only_verified_similar_question(self):
        FakeVectors.stores.clear()
        files = [('rfp.txt', 'RFP', b'requirement'), ('proposal.txt', 'PROPOSAL', b'proposal'),
                 ('qa.txt', 'EXPECTED_QA', 'Q1. 계획은 무엇인가요?\nA: 계획입니다.'.encode())]
        with patch.object(lab, 'configured_gateway', return_value=object()), \
             patch.object(lab, 'configured_embedding_provider', FakeProvider), \
             patch.object(lab, 'open_vector_store', FakeVectors), \
             patch.object(lab, 'QuestionGenerator', FakeGenerator), \
             patch.object(lab, 'SessionDecisionWorkflow', FakeWorkflow):
            prepared = lab._prepare(files)
            sid = prepared['session_id']
            questions = lab._get_session(sid)['questions']
            first = prepared['question']['id']
            # Make a single other question the verified-equivalent one; the rest are rejected by the verifier.
            target = next(q for q in questions if q['id'] != first)
            FakeWorkflow.same_id = target['id']
            store = FakeVectors.stores[f'q:{sid}']
            for row in store.rows:
                row['score'] = 0.9 if row['vector_id'] in {first, target['id']} else 0.5
            store.rows.sort(key=lambda row: -row['score'])
            result = lab._answer(lab.AnswerBody(session_id=sid, transcript='답변입니다'))
            propagated = [item for item in result['propagations'] if item['propagated']]
            self.assertEqual([item['question_id'] for item in propagated], [target['id']])
            session = lab._get_session(sid)
            self.assertEqual(session['question_status'][target['id']], 'complete')
            self.assertNotEqual(result['question']['id'], target['id'])
            # Questions sharing nothing but a completed criterion are no longer auto-skipped.
            self.assertEqual(len(session['question_status']), 2)


if __name__ == '__main__':
    unittest.main()
