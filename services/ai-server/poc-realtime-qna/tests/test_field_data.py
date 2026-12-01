"""현장 Q&A 반영(PTSD-271, BE PR #148): 조회·검색·하한·fieldDataId 반환."""
import os
import unittest
from unittest.mock import patch

from src.ai_eval import agents, be_jobs, field_data

PERSONA = {'personaId': '7', 'name': '보안 위원', 'position': 'PROFESSOR', 'field': 'SECURITY',
           'specialty': '망분리', 'fieldDataId': '12'}
JUDGE = {'key': 'J3', 'focus': '보안·개인정보', 'focus_topics': ['망분리', '접근통제']}
SELECTED = {'data': {'fieldDataId': '12', 'items': [
    {'fieldQuestionId': '1', 'fieldCode': 'SECURITY', 'question': '외부 LLM 호출 때 개인정보는 어떻게 거릅니까?',
     'answer': '마스킹 후 전송', 'sourceType': 'REVIEW', 'askedAt': '2026-10-01'}]}}
SEARCH = {'data': {'items': [
    {'fieldQuestionId': '1', 'text': '외부 LLM 호출 때 개인정보는 어떻게 거릅니까?', 'sameProject': True, 'score': 0.9},
    {'fieldQuestionId': '2', 'text': '망분리 예외 승인 절차는?', 'sameProject': True, 'score': 0.57},
    {'fieldQuestionId': '3', 'text': '인증서 갱신 주기는?', 'sameProject': False, 'score': 0.58},
    {'fieldQuestionId': '4', 'text': '로그 보관 기간은?', 'sameProject': False, 'score': 0.71}]}}


class FieldDataTest(unittest.TestCase):
    def setUp(self):
        self.gets, self.posts = [], []

    def get(self, path):
        self.gets.append(path)
        return 200, SELECTED

    def post(self, path, body):
        self.posts.append((path, body))
        return 200, SEARCH

    def refs(self, persona=PERSONA):
        return field_data.references('job-1', 1, persona, JUDGE, get=self.get, post=self.post,
                                     embed=lambda q: ('BAAI/bge-m3', [0.1] * 4))

    def test_selected_first_then_similar_above_floor_with_same_project_bonus(self):
        refs = self.refs()
        self.assertEqual(self.gets, ['/internal/persona-generation-jobs/job-1/field-data?attemptNo=1&personaId=7'])
        path, body = self.posts[0]
        self.assertEqual((path, body['attemptNo'], body['personaId'], body['model']),
                         ('/internal/persona-generation-jobs/job-1/field-data/search', 1, '7', 'BAAI/bge-m3'))
        self.assertEqual([(r['origin'], r['question']) for r in refs], [
            ('SELECTED', '외부 LLM 호출 때 개인정보는 어떻게 거릅니까?'),   # 연결 자료(같은 문장의 검색 결과는 한 번만)
            ('SIMILAR', '로그 보관 기간은?'),                               # 0.71
            ('SIMILAR', '망분리 예외 승인 절차는?')])                       # 0.57 + 같은 프로젝트 0.05 ≥ 0.6
        # 다른 프로젝트 0.58 은 하한 미달로 뺀다

    def test_no_link_searches_only_and_failures_return_empty(self):
        refs = self.refs({k: v for k, v in PERSONA.items() if k != 'fieldDataId'})
        self.assertEqual(self.gets, [])
        self.assertTrue(all(r['origin'] == 'SIMILAR' for r in refs))
        self.assertEqual(field_data.selected('j', 1, '7', get=lambda p: (404, None)), [])
        self.assertEqual(field_data.similar('j', 1, '7', 'q', post=lambda p, b: (_ for _ in ()).throw(RuntimeError('x')),
                                            embed=lambda q: ('m', [1.0])), [])
        with patch.dict(os.environ, {'PTSSAM_FIELD_DATA': 'off'}):
            self.assertEqual(self.refs(), [])

    def test_judge_agent_payload_carries_field_questions(self):
        payloads = []

        class Gateway:
            def generate_json(self, **kwargs):
                payloads.append(kwargs['payload'])
                return type('R', (), {'data': {'questions': []}})()
        pool = agents.EvidencePool()
        pool.add({'file_id': 'f', 'source_type': 'RFP', 'locator': 'p:1', 'quote': '망분리 요구'})
        with patch.dict(os.environ, {'PTSSAM_AGENT_JUDGES': 'off'}), \
                patch.object(agents, '_seed_pool', return_value=pool):
            with self.assertRaises(ValueError):          # 질문 0개 → 근거 있는 질문 없음
                agents.run_judge_agent(Gateway(), judge=JUDGE, items=[], crosswalk=[], summaries={},
                                       search=lambda *a: [], field_questions=[{'question': 'q', 'origin': 'SELECTED'}])
        self.assertEqual(payloads[0]['field_questions'], [{'question': 'q', 'origin': 'SELECTED'}])


class PersonaResultEchoTest(unittest.TestCase):
    def test_linked_persona_regenerates_and_echoes_field_data_id(self):
        analysis = {'questions': [{'id': 'q1', 'asker': 'J3', 'question_text': '기본 질문', 'evidence_refs': [{'x': 1}]}]}
        judges = {'SECURITY': {'key': 'J3', 'specialty': ''}}
        with patch.object(be_jobs, 'FIELD_ROLE', {'SECURITY': 'SECURITY'}), \
                patch.object(be_jobs, '_needs_own_questions', return_value=False), \
                patch.object(be_jobs.be_registry, 'persona_questions', return_value=[]):
            own = be_jobs._persona_plan(PERSONA, judges, analysis, 'job-1', 1)[4]
            plain = be_jobs._persona_plan({k: v for k, v in PERSONA.items() if k != 'fieldDataId'},
                                          judges, analysis, 'job-1', 1)[4]
        self.assertEqual((own, plain), (True, False))


if __name__ == '__main__':
    unittest.main()
