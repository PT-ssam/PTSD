"""연습 모드 개념 퀴즈: normalization, Korean numbers/units, jamo near-miss, grading, grounding validation,
cloze fallback, cache + best score storage, and the API. Temp DB, fake LLM only."""
import json
import os
import tempfile
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from src.ai_eval import practice_quiz as quiz, rounds
from src.ai_eval.bedrock_gateway import StructuredModelResult, bedrock_schema_subset, validate_bedrock_strict_shape
from src.ai_eval.lab_auth import auth_middleware, router as auth_router

PROPOSAL_QUOTE = ('현대로템은 오렌지라인 152량과 레드라인 74량을 2량 1조로 납품한다. 목표 응답 지연은 200ms 이하이며, '
                  '정비는 신뢰성 중심 유지보수(RCM) 방식으로 수행한다.')
RFP_QUOTE = '기본 계약에는 오렌지라인 차량 152량, 레드라인 차량 74량이 포함된다. 레드라인 58량은 5년 이내 옵션이다.'


def analysis():
    prop = {'file_id': 'f-prop', 'source_type': 'PROPOSAL', 'locator': 'paragraph:4', 'quote': PROPOSAL_QUOTE, 'section': '1. 개요'}
    rfp = {'file_id': 'f-rfp', 'source_type': 'RFP', 'locator': 'paragraph:2', 'quote': RFP_QUOTE}
    return {'analyzed_at': '2026-11-10T00:00:00+00:00',
            'evaluation_items': [{'key': 'I1', 'name': '기술 접근법', 'points': 30, 'judge_key': 'J2', 'evidence_refs': [rfp]},
                                 {'key': 'I2', 'name': '품질보증', 'points': 20, 'judge_key': 'J4', 'evidence_refs': []}],
            'judges': [{'key': 'J2', 'name': '기술 위원'}, {'key': 'J4', 'name': '품질 위원'}],
            'alignment': [{'requirement': '기본 물량 152량을 납품해야 한다.', 'item_key': 'I1', 'rfp_ref': rfp,
                           'proposal_refs': [prop]}],
            'questions': [{'id': 'q1', 'question_text': '기본 물량은?', 'item_key': 'I1', 'criterion_key': 'c1',
                           'evidence_refs': [prop]}]}


class FakeQuizGateway:
    items = None
    fail = False
    calls = []

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload, temperature=0):
        validate_bedrock_strict_shape(bedrock_schema_subset(schema))
        FakeQuizGateway.calls.append(schema_name)
        if FakeQuizGateway.fail:
            raise RuntimeError('model down')
        if schema_name == 'ptssam_practice_quiz_grade':
            data = {'correct': '200' in payload['answer'] or '현지' in payload['answer'], 'feedback': '핵심을 말했습니다.'}
        else:
            src = {s['source_type']: s['id'] for s in payload['sources']}
            data = {'items': FakeQuizGateway.items(src) if FakeQuizGateway.items else [
                {'type': 'NUMBER', 'question': '제안서의 목표 응답 지연은?', 'answer': '200ms', 'accepted_answers': ['0.2초'],
                 'answer_format': 'NUMBER', 'source_id': src['PROPOSAL'], 'explanation': '제안서에 200ms 이하로 적었습니다.'},
                {'type': 'TERM', 'question': '제안서의 정비 방식은?', 'answer': '신뢰성 중심 유지보수', 'accepted_answers': ['RCM'],
                 'answer_format': 'SHORT', 'source_id': src['PROPOSAL'], 'explanation': 'RCM 방식입니다.'},
                {'type': 'NUMBER', 'question': '레드라인 옵션 물량은?', 'answer': '58량', 'accepted_answers': [],
                 'answer_format': 'NUMBER', 'source_id': src['RFP'], 'explanation': '5년 이내 옵션입니다.'},
                {'type': 'REQUIREMENT', 'question': '기본 물량 요구에 대한 우리 대응은?', 'answer': '오렌지라인 152량과 레드라인 74량을 2량 1조로 납품한다',
                 'accepted_answers': [], 'answer_format': 'FREE', 'source_id': src['PROPOSAL'], 'explanation': '요구 물량을 그대로 납품합니다.'},
                # dropped: number not in its source paragraph (ungrounded)
                {'type': 'NUMBER', 'question': '예비 차량 수는?', 'answer': '12량', 'accepted_answers': [],
                 'answer_format': 'NUMBER', 'source_id': src['PROPOSAL'], 'explanation': ''},
                # dropped: the question gives the answer away
                {'type': 'TERM', 'question': 'RCM, 즉 신뢰성 중심 유지보수의 약어는?', 'answer': 'RCM', 'accepted_answers': [],
                 'answer_format': 'SHORT', 'source_id': src['PROPOSAL'], 'explanation': ''},
            ]}
        Draft202012Validator(schema).validate(data)
        return StructuredModelResult(data=data, model_id='fake', latency_ms=1, retry_count=0)


class NormalizationTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(quiz.normalize(' 신뢰성  중심-유지보수 '), quiz.normalize('신뢰성중심유지보수'))
        self.assertEqual(quiz.normalize('RCM'), quiz.normalize('rcm'))
        self.assertEqual(quiz.normalize('１５２량'), quiz.normalize('152량'))   # full-width digits (NFKC)
        self.assertEqual(quiz.normalize('1,200원'), quiz.normalize('1200원'))

    def test_korean_numbers(self):
        self.assertEqual(quiz.parse_korean_number('3억 5천만'), 350_000_000)
        self.assertEqual(quiz.parse_korean_number('3.5억'), 350_000_000)
        self.assertEqual(quiz.parse_korean_number('5천만'), 50_000_000)
        self.assertEqual(quiz.parse_korean_number('1,200'), 1200)
        self.assertEqual(quiz.parse_korean_number('152'), 152)
        self.assertIsNone(quiz.parse_korean_number('없음'))

    def test_quantities_and_units(self):
        self.assertEqual(quiz.quantities('152량, 99.5퍼센트, 200 ms'), [(152, '량'), (99.5, '%'), (200, 'ms')])
        self.assertEqual(quiz.quantities('5년 이내'), [(5, '년')])

    def test_jamo_distance(self):
        self.assertEqual(quiz.jamo('강'), 'ㄱㅏㅇ')
        self.assertEqual(quiz.edit_distance(quiz.jamo('유지보수'), quiz.jamo('유지보숴')), 1)   # ㅜ→ㅝ: one jamo substitution
        self.assertGreater(quiz.jamo_similarity('유지보수', '유지보숴'), 0.8)
        self.assertLess(quiz.jamo_similarity('유지보수', '품질보증'), 0.6)


class GradingTest(unittest.TestCase):
    def test_number(self):
        item = {'type': 'NUMBER', 'answer': '152량'}
        self.assertEqual(quiz.grade(item, '152 량')['verdict'], 'exact')
        self.assertEqual(quiz.grade(item, '152량입니다')['verdict'], 'exact')
        self.assertEqual(quiz.grade(item, '152')['verdict'], 'unit_missing')
        self.assertTrue(quiz.grade(item, '152')['correct'])
        self.assertEqual(quiz.grade(item, '152개')['verdict'], 'unit_mismatch')
        self.assertFalse(quiz.grade(item, '150량')['correct'])
        self.assertEqual(quiz.grade(item, '모르겠음')['verdict'], 'no_number')
        self.assertTrue(quiz.grade({'type': 'NUMBER', 'answer': '3억 5천만 원'}, '3.5억원')['correct'])
        self.assertTrue(quiz.grade({'type': 'NUMBER', 'answer': '200ms', 'accepted_answers': ['0.2초']}, '0.2 초')['correct'])

    def test_text(self):
        item = {'type': 'TERM', 'answer': '신뢰성 중심 유지보수', 'accepted_answers': ['RCM']}
        self.assertEqual(quiz.grade(item, '신뢰성중심유지보수')['verdict'], 'exact')
        self.assertEqual(quiz.grade(item, 'rcm')['verdict'], 'exact')
        self.assertEqual(quiz.grade(item, '신뢰성 중심 유지보숴')['verdict'], 'near')   # typo
        self.assertFalse(quiz.grade(item, '예방 정비')['correct'])
        self.assertFalse(quiz.grade({'type': 'TERM', 'answer': '2량 1조 편성'}, '3량 1조 편성')['correct'])   # typo rule ≠ number
        self.assertEqual(quiz.grade(item, '   ')['verdict'], 'empty')

    def test_short_answers_do_not_get_near_miss(self):
        self.assertFalse(quiz.grade({'type': 'TERM', 'answer': 'AI'}, 'AX')['correct'])

    def test_free_keyword_fallback(self):
        item = {'type': 'REQUIREMENT', 'answer': '매사추세츠 최종 조립 공장에서 현지 인력을 채용하고 훈련한다'}
        self.assertTrue(quiz.grade(item, '매사추세츠 공장에서 현지 인력 채용, 훈련')['correct'])
        self.assertFalse(quiz.grade(item, '잘 하겠습니다')['correct'])
        numeric = {'type': 'REQUIREMENT', 'answer': '오렌지라인 152량을 2량 1조로 납품한다'}
        self.assertFalse(quiz.grade(numeric, '오렌지라인 150량을 2량 1조로 납품')['correct'])   # wrong number

    def test_free_llm_judge(self):
        item = {'type': 'REQUIREMENT', 'question': 'q', 'answer': '목표 지연 200ms 이하로 설계'}
        result = quiz.grade(item, '응답을 200밀리초 안으로 맞춥니다', gateway=FakeQuizGateway())
        self.assertEqual(result['verdict'], 'llm')
        self.assertTrue(result['correct'])
        FakeQuizGateway.fail = True
        try:
            fallback = quiz.grade(item, '목표 지연을 200ms 이하로 설계', gateway=FakeQuizGateway())
        finally:
            FakeQuizGateway.fail = False
        self.assertTrue(fallback['correct'])


class GenerationTest(unittest.TestCase):
    def setUp(self):
        FakeQuizGateway.items, FakeQuizGateway.fail, FakeQuizGateway.calls = None, False, []

    def test_section_sources_proposal_first_with_rfp_kept(self):
        sources, pairs = quiz.section_sources(analysis(), 'I1')
        self.assertEqual([s['source_type'] for s in sources], ['PROPOSAL', 'RFP'])
        self.assertEqual([s['id'] for s in sources], ['S1', 'S2'])
        self.assertEqual(pairs, [{'requirement': '기본 물량 152량을 납품해야 한다.', 'proposal_source_ids': ['S1']}])
        self.assertEqual(quiz.section_sources(analysis(), 'I2'), ([], []))

    def test_llm_items_are_validated(self):
        sources, pairs = quiz.section_sources(analysis(), 'I1')
        items, generator = quiz.generate_items(analysis(), {'key': 'I1', 'name': '기술 접근법'}, sources, pairs,
                                               gateway=FakeQuizGateway())
        self.assertEqual(generator, 'llm')
        self.assertEqual([i['answer'] for i in items], ['200ms', '신뢰성 중심 유지보수', '58량',
                                                        '오렌지라인 152량과 레드라인 74량을 2량 1조로 납품한다'])
        self.assertEqual(items[3]['answer_format'], 'FREE')
        self.assertTrue(all(len(i['id']) == 12 for i in items))

    def test_fallback_to_cloze_when_model_fails(self):
        FakeQuizGateway.fail = True
        sources, pairs = quiz.section_sources(analysis(), 'I1')
        items, generator = quiz.generate_items(analysis(), {'key': 'I1', 'name': 'x'}, sources, pairs, gateway=FakeQuizGateway())
        self.assertEqual(generator, 'cloze')
        self.assertTrue(items)
        for item in items:
            self.assertIn('____', item['question'])
            source = next(s for s in sources if s['id'] == item['source_id'])
            self.assertIn(item['answer'].replace(' ', ''), source['quote'].replace(' ', ''))
            self.assertTrue(quiz.grade(item, item['answer'])['correct'])

    def test_cloze_blanks_number_and_unit(self):
        items = quiz.cloze_items([{'id': 'S1', 'quote': '목표 응답 지연은 200ms 이하이다.'}])
        self.assertEqual(items[0]['answer'], '200ms')
        self.assertEqual(items[0]['question'], '빈칸에 들어갈 값은? “목표 응답 지연은 ____ 이하이다.”')

    def test_public_item_hides_answer(self):
        sources, pairs = quiz.section_sources(analysis(), 'I1')
        items, _ = quiz.generate_items(analysis(), {'key': 'I1', 'name': 'x'}, sources, pairs, gateway=FakeQuizGateway())
        public = quiz.public_item(items[0])
        self.assertNotIn('answer', public)
        self.assertNotIn('accepted_answers', public)
        self.assertEqual(public['time_limit_sec'], quiz.TIME_LIMITS['NUMBER'])


class QuizApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3'})
        self.env.start()
        FakeQuizGateway.items, FakeQuizGateway.fail, FakeQuizGateway.calls = None, False, []
        self.gw = patch.object(quiz, '_gateway', lambda: FakeQuizGateway())
        self.gw.start()
        app = FastAPI()
        app.middleware('http')(auth_middleware)
        app.include_router(auth_router)
        app.include_router(quiz.router)
        self.client, self.other = TestClient(app), TestClient(app)
        for client, email in ((self.client, 'q@example.com'), (self.other, 'o@example.com')):
            self.assertEqual(client.post('/api/auth/register', json={'email': email, 'password': 'correct horse battery staple'}).status_code, 200)
        self.owner = self.client.get('/api/auth/me').json()['user']['id']
        self.pid = str(uuid.uuid4())
        with rounds._db() as db:
            db.execute('INSERT INTO lab_projects(id,title,owner_id,status,analysis_json) VALUES(?,?,?,?,?)',
                       (self.pid, '퀴즈 테스트', self.owner, 'READY', json.dumps(analysis(), ensure_ascii=False)))
            db.execute('INSERT INTO lab_project_files(id,project_id,kind,filename,size,stored_path) VALUES(?,?,?,?,?,?)',
                       ('f-prop', self.pid, 'PROPOSAL', '제안서.pdf', 10, '/dev/null'))

    def tearDown(self):
        self.gw.stop()
        self.client.close(); self.other.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_flow_cache_grade_and_best_score(self):
        sections = self.client.get(f'/api/proposals/{self.pid}/practice/sections').json()['sections']
        self.assertEqual([(s['key'], s['question_count'], s['quiz_ready']) for s in sections], [('I1', 1, False), ('I2', 0, False)])
        first = self.client.get(f'/api/proposals/{self.pid}/practice/quiz/I1')
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertFalse(body['cached'])
        self.assertEqual(len(body['items']), 4)
        self.assertTrue(all('answer' not in item for item in body['items']))
        again = self.client.get(f'/api/proposals/{self.pid}/practice/quiz/I1').json()
        self.assertTrue(again['cached'])
        self.assertEqual(FakeQuizGateway.calls.count('ptssam_practice_quiz'), 1)   # cached per proposal/section

        number = next(i for i in body['items'] if i['type'] == 'NUMBER' and '지연' in i['question'])
        ok = self.client.post(f'/api/proposals/{self.pid}/practice/quiz/I1/grade', json={'item_id': number['id'], 'answer': '200 ms'}).json()
        self.assertTrue(ok['correct'])
        self.assertEqual(ok['expected'], '200ms')
        self.assertEqual(ok['source']['file_name'], '제안서.pdf')
        self.assertEqual(ok['source']['locator'], 'paragraph:4')
        wrong = self.client.post(f'/api/proposals/{self.pid}/practice/quiz/I1/grade', json={'item_id': number['id'], 'answer': '300ms'}).json()
        self.assertFalse(wrong['correct'])
        timeout = self.client.post(f'/api/proposals/{self.pid}/practice/quiz/I1/grade', json={'item_id': number['id'], 'timed_out': True}).json()
        self.assertEqual(timeout['verdict'], 'timeout')

        r1 = self.client.post(f'/api/proposals/{self.pid}/practice/quiz/I1/result', json={'score': 500, 'correct': 3, 'total': 4, 'max_combo': 2}).json()
        self.assertTrue(r1['new_best'])
        r2 = self.client.post(f'/api/proposals/{self.pid}/practice/quiz/I1/result', json={'score': 300, 'correct': 2, 'total': 4, 'max_combo': 3}).json()
        self.assertFalse(r2['new_best'])
        self.assertEqual(r2['best_score'], 500)
        best = next(s for s in self.client.get(f'/api/proposals/{self.pid}/practice/sections').json()['sections'] if s['key'] == 'I1')['best']
        self.assertEqual((best['best_score'], best['best_correct'], best['best_combo'], best['plays']), (500, 3, 3, 2))

    def test_other_users_cannot_open_the_quiz(self):
        self.assertEqual(self.other.get(f'/api/proposals/{self.pid}/practice/quiz/I1').status_code, 404)
        self.assertEqual(self.other.get(f'/api/proposals/{self.pid}/practice/sections').status_code, 404)

    def test_reanalysis_invalidates_cache(self):
        self.client.get(f'/api/proposals/{self.pid}/practice/quiz/I1')
        changed = analysis() | {'analyzed_at': '2026-11-12T00:00:00+00:00'}
        with rounds._db() as db:
            db.execute('UPDATE lab_projects SET analysis_json=? WHERE id=?', (json.dumps(changed, ensure_ascii=False), self.pid))
        self.assertFalse(self.client.get(f'/api/proposals/{self.pid}/practice/quiz/I1').json()['cached'])

    def test_section_without_sources(self):
        res = self.client.get(f'/api/proposals/{self.pid}/practice/quiz/I2')
        self.assertEqual(res.status_code, 409)


if __name__ == '__main__':
    unittest.main()
