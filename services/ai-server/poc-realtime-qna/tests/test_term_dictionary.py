"""제안별 용어 사전: 추출 · 교정(오교정 없음) · Whisper 힌트 전달 · API 소유자 확인 · 판정 프롬프트. 네트워크 · 모델 없음."""
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src import web_demo
from src.ai_eval import lab_store, proposals, term_dictionary as T
from src.ai_eval.bedrock_gateway import StructuredModelResult
from src.ai_eval.decision_workflow import SessionDecisionWorkflow
from src.ai_eval.lab_auth import auth_middleware, router as auth_router
from src.ai_eval.prompts import ANSWER_JUDGMENT_PROMPT

DOC = '''
제안요청서 SER-004 요구사항: 레이크하우스 기반 통합 저장소를 구축한다. SER-004는 필수다.
레이크하우스 정합성 검증은 매일 수행한다. 정합성 점검 결과는 대시보드로 제공한다.
데이터는 MariaDB와 Redis에 저장하고 BGE-M3로 임베딩한다. 응답 시간은 2초 이내, 가용성 99.5% 이상.
차량 152량을 76개 조로 편성한다. 품질 감사는 품질 감사 계획에 따른다. 망연계 구간은 망연계 솔루션으로 분리한다.
문서 번호 Q1, A1.01 은 용어가 아니다. 그리고 그리고 그리고 하지만 하지만.
'''


class ExtractTest(unittest.TestCase):
    def test_kinds_frequency_and_noise(self):
        terms, vocab = T.extract_terms([DOC])
        by = {item['term']: item for item in terms}
        self.assertEqual(by['SER-004']['kind'], 'id')
        self.assertEqual(by['SER-004']['freq'], 2)
        for term in ('MariaDB', 'Redis', 'BGE-M3'):
            self.assertEqual(by[term]['kind'], 'acronym')
        for term in ('2초', '99.5%', '152량', '76개'):
            self.assertEqual(by[term]['kind'], 'number')
        for term in ('레이크하우스', '정합성', '망연계'):
            self.assertEqual(by[term]['kind'], 'noun')       # 조사를 벗기고 2번 이상 나온 3음절 이상 명사
        self.assertEqual(by['품질 감사']['kind'], 'phrase')
        for noise in ('Q1', 'A1.01', '그리고', '하지만', '대시보드로', '임베딩한다'):
            self.assertNotIn(noise, by)                     # 문서 내부 번호 · 불용어 · 조사 붙은 형태 · 동사형
        self.assertNotIn('통합', by)                         # 한 번만 나온 일반어
        self.assertIn('레이크하우스', vocab)
        # 점수 순: ID(가중치 3)가 같은 빈도의 명사보다 앞
        order = [item['term'] for item in terms]
        self.assertLess(order.index('SER-004'), order.index('정합성'))

    def test_cap_and_empty(self):
        many = ' '.join(f'ABC{i}X 장비{i}목록 ' * 2 for i in range(300))
        terms, _ = T.extract_terms([many], limit=50)
        self.assertEqual(len(terms), 50)
        self.assertEqual(T.extract_terms([]), ([], []))


class CorrectTest(unittest.TestCase):
    def setUp(self):
        terms, vocab = T.extract_terms([DOC])
        self.d = T.Dictionary([item['term'] for item in terms] + ['EKS', 'AI'], frozenset(vocab))

    def fix(self, text):
        return T.correct_transcript(text, self.d)

    def test_positive(self):
        cases = {
            '레이크 하우스는 매일 갱신합니다.': '레이크하우스는 매일 갱신합니다.',          # 띄어쓰기 변형, 조사 · 문장부호 유지
            '에스이알 공공사 요구는 충족합니다': 'SER-004 요구는 충족합니다',                # 한글로 읽은 ID
            '에스 이 알 공 공 사를 보면': 'SER-004를 보면',                                # 한 글자씩 끊어 읽은 ID
            'ser 004 항목': 'SER-004 항목',                                               # 대소문자 · 하이픈
            'Maria DB에 저장합니다': 'MariaDB에 저장합니다',                               # 영문 띄어쓰기
            'bge m3로 임베딩': 'BGE-M3로 임베딩',
            '이케이에스에 배포합니다': 'EKS에 배포합니다',                                  # 3글자 이상 약어 읽기
            '정함성 점검을 합니다': '정합성 점검을 합니다',                                # 받침 하나 차이(자모 거리)
            '레이크하오스에 적재합니다': '레이크하우스에 적재합니다',                       # 긴 용어는 자모 하나 차이까지
        }
        for heard, want in cases.items():
            text, corrections = self.fix(heard)
            self.assertEqual(text, want, heard)
            self.assertEqual(len(corrections), 1, heard)
        _, corrections = self.fix('정함성 점검')
        self.assertEqual(corrections[0]['kind'], 'fuzzy')
        self.assertLessEqual(corrections[0]['distance'], T.FUZZY_THRESHOLD)

    def test_no_false_replacement(self):
        unchanged = [
            '네 좋은 질문 감사합니다. 그 부분은 제가 바로 말씀드리겠습니다.',
            '아이가 학교에 갑니다',                 # 'AI' 읽기(2글자)는 일반어와 겹쳐 바꾸지 않는다
            '정확성을 높였습니다',                  # 정합성과 자모 하나(모음 ㅏ/ㅘ) + 받침이 달라 거리 초과
            '협력자 분들과 같이 했습니다',           # 일반어
            '망년회 구간은',                        # 망연계와 첫소리 · 끝 글자가 달라 짧은 용어 기준을 넘는다
            '에스이알 요구사항입니다',               # ID의 숫자가 없으면 ID로 바꾸지 않는다
            '에스이알 오 번입니다',                  # 숫자 값이 다르면(5 ≠ 4) 바꾸지 않는다
            '차량 125량을 67개 조로',               # 숫자는 어떤 경우에도 바꾸지 않는다
            '레이크하우스는 이미 맞습니다',           # 이미 맞는 용어
            '통합 저장소를 구축합니다',              # 문서에 있는 단어
            '',
        ]
        for heard in unchanged:
            self.assertEqual(self.fix(heard), (heard, []), heard)
        self.assertEqual(T.correct_transcript('레이크 하우스', None), ('레이크 하우스', []))
        self.assertEqual(T.correct_transcript('레이크 하우스', T.Dictionary()), ('레이크 하우스', []))

    def test_short_terms_need_near_identical_sound(self):
        d = T.Dictionary(['협력사', '불량률'])
        self.assertEqual(T.correct_transcript('협력자', d), ('협력자', []))          # 자모 하나가 통째로 다름(ㅅ/ㅈ)
        self.assertEqual(T.correct_transcript('분량률이 낮습니다', d)[0], '불량률이 낮습니다')  # 비슷한 받침(ㄴ/ㄹ)

    def test_phrase_terms_only_fix_spacing(self):
        d = T.Dictionary(['품질 감사', '매개변수'])
        self.assertEqual(T.correct_transcript('품질검사에 이행을', d), ('품질검사에 이행을', []))   # 다른 실제 단어
        self.assertEqual(T.correct_transcript('품질감사를 받습니다', d), ('품질감사를 받습니다', []))  # 붙여 쓴 구는 그대로 둔다
        self.assertEqual(T.correct_transcript('매개반수로 반영합니다', d)[0], '매개변수로 반영합니다')

    def test_vocab_guard(self):
        d = T.Dictionary(['정합성'], frozenset({'정함성'}))   # 문서에 그대로 나온 말은 고치지 않는다
        self.assertEqual(T.correct_transcript('정함성 점검', d), ('정함성 점검', []))


class HotwordTest(unittest.TestCase):
    def test_prompt_budget_and_filters(self):
        terms = ['SER-004', '152량', '99.5%', '레이크하우스', 'MariaDB', '레이크하우스'] + [f'용어{i}번째' for i in range(200)]
        prompt = T.hotword_prompt(terms, budget=60)
        self.assertTrue(prompt.startswith('SER-004, 레이크하우스, MariaDB'))
        self.assertNotIn('152량', prompt)                    # 숫자 용어는 힌트에 넣지 않는다
        self.assertEqual(prompt.count('레이크하우스'), 1)
        self.assertLessEqual(T._estimate_tokens(prompt), 60)
        self.assertLessEqual(len(T.hotword_prompt(terms, count_tokens=len)), T.HOTWORD_TOKEN_BUDGET)
        self.assertEqual(T.hotword_prompt([]), '')


class _Segment:
    def __init__(self, text):
        self.text = text


class _HotwordEngine:
    calls: list = []

    def transcribe(self, samples, language=None, beam_size=5, vad_filter=False, hotwords=None, initial_prompt=None):
        _HotwordEngine.calls.append({'language': language, 'hotwords': hotwords, 'initial_prompt': initial_prompt,
                                     'beam_size': beam_size, 'vad_filter': vad_filter})
        return [_Segment(' 전사 ')], None


class _PromptOnlyEngine:
    calls: list = []

    def transcribe(self, samples, language=None, beam_size=5, vad_filter=False, initial_prompt=None):
        _PromptOnlyEngine.calls.append({'initial_prompt': initial_prompt})
        return [_Segment('전사')], None


class HotwordPlumbingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        repo, _ = web_demo.FASTER_WHISPER_MODELS['faster-whisper']
        (Path(self.tmp.name) / '.cache' / 'huggingface' / 'hub' / f'models--{repo}' / 'snapshots' / 'x').mkdir(parents=True)
        self.patches = [patch.object(web_demo.Path, 'home', lambda: Path(self.tmp.name)),
                        patch.object(web_demo, '_decode_audio_16k', lambda data: [0.0])]
        for item in self.patches:
            item.start()
        _HotwordEngine.calls, _PromptOnlyEngine.calls = [], []

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.tmp.cleanup()

    def run_with(self, engine, **kwargs):
        with patch.object(web_demo, '_cached_voice_model', lambda key, factory: engine):
            return web_demo._local_transcribe('faster-whisper', b'audio', 'ko', log=False, **kwargs)

    def test_hotwords_passed_only_when_given(self):
        self.assertEqual(self.run_with(_HotwordEngine()), '전사')
        self.assertEqual(_HotwordEngine.calls[-1], {'language': 'ko', 'hotwords': None, 'initial_prompt': None,
                                                    'beam_size': 1, 'vad_filter': False})   # 예전과 같은 호출
        self.run_with(_HotwordEngine(), hotwords=['SER-004', '152량', '레이크하우스'])
        self.assertEqual(_HotwordEngine.calls[-1]['hotwords'], 'SER-004, 레이크하우스')
        self.assertIsNone(_HotwordEngine.calls[-1]['initial_prompt'])

    def test_falls_back_to_initial_prompt(self):
        self.run_with(_PromptOnlyEngine(), hotwords=['레이크하우스'])
        self.assertEqual(_PromptOnlyEngine.calls[-1]['initial_prompt'], '레이크하우스')

    def test_real_tokenizer_bounds_prompt(self):
        engine = _HotwordEngine()
        engine.hf_tokenizer = SimpleNamespace(encode=lambda text, add_special_tokens=False: SimpleNamespace(ids=list(text)))
        self.run_with(engine, hotwords=[f'용어{chr(0xAC00 + i)}' for i in range(200)])
        self.assertLessEqual(len(' ' + _HotwordEngine.calls[-1]['hotwords']), T.HOTWORD_TOKEN_BUDGET)

    def test_installed_faster_whisper_supports_hotwords(self):
        from faster_whisper import WhisperModel
        self.assertEqual(web_demo._transcribe_hint_parameter(WhisperModel), 'hotwords')


class _JudgeGateway:
    def __init__(self):
        self.calls = []

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload, temperature=0):
        self.calls.append((system_prompt, payload))
        return StructuredModelResult(data={'status': 'complete', 'criterion_key': payload['criterion_key'],
                                           'satisfied_points': [], 'missing_points': [], 'rationale': 'r',
                                           'confidence': 0.9}, model_id='fake', latency_ms=1, retry_count=0)


class JudgePromptTest(unittest.TestCase):
    def test_dictionary_in_context_with_instruction(self):
        gateway = _JudgeGateway()
        ref = [{'file_id': 'f', 'source_type': 'RFP', 'locator': 'p.1', 'quote': '근거'}]
        workflow = SessionDecisionWorkflow(gateway)
        workflow.judge_answer(question_id='q', criterion_key='c', question_text='질문', answer_transcript='답',
                              evidence=ref, term_dictionary=['SER-004', '레이크하우스'])
        workflow.judge_answer(question_id='q', criterion_key='c', question_text='질문', answer_transcript='답', evidence=ref)
        (prompt, payload), (_, plain) = gateway.calls
        self.assertEqual(payload['term_dictionary'], ['SER-004', '레이크하우스'])
        self.assertNotIn('term_dictionary', plain)
        self.assertIn('term_dictionary', prompt)
        self.assertIn('unclassified로 두지 말고', ANSWER_JUDGMENT_PROMPT)

    def test_judge_terms_bounded(self):
        d = T.Dictionary([f'긴용어이름{i:04d}' * 3 for i in range(500)])
        picked = T.judge_terms(d)
        self.assertLessEqual(len(picked), T.JUDGE_TERM_LIMIT)
        self.assertLessEqual(sum(len(t) + 2 for t in picked), T.JUDGE_TERM_CHARS + 2)
        self.assertEqual(T.judge_terms(None), [])


PASSWORD = 'correct horse battery 42'


class TermApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3'})
        self.env.start()
        app = FastAPI()
        app.middleware('http')(auth_middleware)
        app.include_router(auth_router)
        app.include_router(proposals.router)
        self.a, self.b = TestClient(app), TestClient(app)
        ids = []
        for client, email in ((self.a, 'a@example.com'), (self.b, 'b@example.com')):
            res = client.post('/api/auth/register', json={'email': email, 'password': PASSWORD})
            self.assertEqual(res.status_code, 200, res.text)
            ids.append(res.json()['user']['id'])
        self.owner = ids[0]
        # 이 변경 전에 분석된 제안: 파일은 있고 용어 사전은 없다 → 처음 조회할 때 만든다.
        self.pid = str(uuid.uuid4())
        doc = Path(self.tmp.name) / 'rfp.md'
        doc.write_text(DOC, encoding='utf-8')
        with lab_store._connect() as db:
            db.execute('INSERT INTO lab_projects(id,title,owner_id,status,analysis_json) VALUES(?,?,?,?,?)',
                       (self.pid, '제안', self.owner, 'READY', '{}'))
            db.execute('INSERT INTO lab_project_files(id,project_id,kind,filename,size,stored_path) VALUES(?,?,?,?,?,?)',
                       ('f1', self.pid, 'RFP', 'rfp.md', doc.stat().st_size, str(doc)))

    def tearDown(self):
        self.a.close()
        self.b.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_lazy_build_crud_and_owner_checks(self):
        url = f'/api/proposals/{self.pid}/terms'
        listed = self.a.get(url)
        self.assertEqual(listed.status_code, 200, listed.text)
        terms = {t['term']: t for t in listed.json()['terms']}
        self.assertEqual(terms['SER-004']['source'], 'auto')
        self.assertIn('레이크하우스', terms)
        # 다른 사용자: 목록 · 추가 · 삭제 모두 404, 아무것도 바뀌지 않는다
        self.assertEqual(self.b.get(url).status_code, 404)
        self.assertEqual(self.b.post(url, json={'term': '침입'}).status_code, 404)
        self.assertEqual(self.b.delete(f"{url}/{terms['SER-004']['id']}").status_code, 404)
        # 추가(정규화 · 중복은 같은 항목) · 검증
        added = self.a.post(url, json={'term': '  프라이빗   엔드포인트 '})
        self.assertEqual(added.status_code, 201, added.text)
        self.assertEqual(added.json()['term']['term'], '프라이빗 엔드포인트')
        self.assertEqual(added.json()['term']['source'], 'user')
        self.assertEqual(self.a.post(url, json={'term': '프라이빗 엔드포인트'}).json()['term']['id'], added.json()['term']['id'])
        self.assertEqual(self.a.post(url, json={'term': '   '}).status_code, 422)
        self.assertEqual(self.a.post(url, json={'term': '가' * 61}).status_code, 422)
        self.assertEqual(self.a.post(url, json={'term': 'x', 'extra': 1}).status_code, 422)
        listed = self.a.get(url).json()['terms']
        self.assertEqual(listed[0]['term'], '프라이빗 엔드포인트')          # 사용자 용어가 먼저
        # 자동 용어 삭제 → 재분석(재추출) 때도 되살아나지 않는다
        self.assertEqual(self.a.delete(f"{url}/{terms['SER-004']['id']}").json(), {'deleted': True})
        self.assertEqual(self.a.delete(f"{url}/{terms['SER-004']['id']}").status_code, 404)
        T.build_from_texts(self.pid, [DOC])
        after = [t['term'] for t in self.a.get(url).json()['terms']]
        self.assertNotIn('SER-004', after)
        self.assertIn('프라이빗 엔드포인트', after)                          # 사용자 용어는 재추출에도 남는다
        self.assertEqual(T.load_dictionary(self.pid).terms[0], '프라이빗 엔드포인트')
        # 다시 직접 넣으면 사용자 용어로 되살아난다
        self.assertEqual(self.a.post(url, json={'term': 'SER-004'}).json()['term']['source'], 'user')
        self.assertEqual(self.a.get('/api/proposals/nope/terms').status_code, 404)

    def test_purge_removes_dictionary(self):
        T.build_from_texts(self.pid, [DOC])
        lab_store.soft_delete_proposal(self.pid, self.owner)
        self.assertTrue(proposals.purge_proposal(self.pid))
        with T._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM lab_term_dictionary WHERE project_id=?', (self.pid,)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM lab_term_vocab WHERE project_id=?', (self.pid,)).fetchone()[0], 0)

    def test_load_dictionary_never_raises(self):
        with patch.object(T, '_db', side_effect=RuntimeError('db down')):
            self.assertEqual(T.load_dictionary(self.pid).terms, [])
        self.assertEqual(T.load_dictionary(None).terms, [])


if __name__ == '__main__':
    unittest.main()
