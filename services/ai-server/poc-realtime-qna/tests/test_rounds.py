"""v11 practice rounds, 4-indicator reports and dashboard (담당 B). Temp DB/vectors/audio, fake AI only."""
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from src.evaluation import aggregate_indicator_scores
from src.ai_eval import lab_store, question_store, round_reports, rounds, term_dictionary
from src.ai_eval.bedrock_gateway import StructuredModelResult, bedrock_schema_subset, validate_bedrock_strict_shape
from src.ai_eval.lab_auth import auth_middleware, router as auth_router
from src.ai_eval.local_vector_store import LocalVectorStore

JUDGES = ['J1', 'J2', 'J3', 'J4', 'J5']
INDICATORS = ['accuracy', 'logic', 'persuasion', 'attitude']
LONG_PARTIAL = '저희는 망분리 환경에서 클라우드 LLM을 호출하지 않고 온프레미스 GPU 서버에 모델을 올려 처리합니다. 외부 API는 사용하지 않습니다.'


class FakeProvider:
    """Orthogonal one-hot vectors per distinct text unless a text is pinned to a shared vector."""
    model_id = 'fake-embed'
    dimensions = 64
    pinned: dict = {}
    registry: dict = {}

    def embed(self, texts):
        out = []
        for text in texts:
            if text in self.pinned:
                vector = self.pinned[text]
            else:
                index = self.registry.setdefault(text, len(self.registry) % (self.dimensions - 1))
                vector = tuple(1.0 if i == index else 0.0 for i in range(self.dimensions))
            out.append(SimpleNamespace(vector=vector))
        return out


class FakeGateway:
    """Dispatches by schema name; every answer is validated against the requested schema."""
    judgment_statuses: list = []
    status_by_question: dict = {}  # question_id -> status (async judgments may run in any order)
    judge_gate = None              # threading.Event: judgments block until set
    dynamic_count = 2
    scores: dict = {}            # {indicator: {judge: score}} or {indicator: score}
    accuracy_na: set = set()      # judges answering accuracy.applicable=false (v6 N/A)
    audit_status = 'PASS'
    interrupt = True
    calls: list = []
    requests: list = []

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload, temperature=0):
        validate_bedrock_strict_shape(bedrock_schema_subset(schema))
        FakeGateway.calls.append(schema_name)
        FakeGateway.requests.append((schema_name, system_prompt, payload))
        data = getattr(self, '_' + schema_name)(payload, schema)
        Draft202012Validator(schema).validate(data)
        return StructuredModelResult(data=data, model_id='fake', latency_ms=1, retry_count=0)

    def _ptssam_answer_judgment(self, payload, schema):
        if FakeGateway.judge_gate is not None:
            assert FakeGateway.judge_gate.wait(10), 'judge gate never opened'
        status = FakeGateway.status_by_question.get(payload['question_id']) or (
            FakeGateway.judgment_statuses.pop(0) if FakeGateway.judgment_statuses else 'complete')
        return {'status': status, 'criterion_key': payload['criterion_key'], 'satisfied_points': ['일부'],
                'missing_points': ['근거 수치'] if status == 'incomplete' else [], 'rationale': '판정', 'confidence': 0.9}

    def _ptssam_dynamic_question_batch(self, payload, schema):
        ref = payload['source_evidence'][0]
        return {'criterion_key': payload['criterion_key'], 'generation_stage': 'DYNAMIC', 'questions': [{
            'question_text': f"꼬리질문 {n}: {payload['current_question']} 근거 수치는 무엇인가요?",
            'criterion_key': payload['criterion_key'], 'purpose': '보완', 'attitude': 'CHALLENGING',
            'expert_roles': ['TEC'], 'priority': 1, 'evidence_refs': [{**ref, 'quote': ref['quote'][:10]}]}
            for n in range(1, FakeGateway.dynamic_count + 1)]}

    def _ptssam_similarity_propagation_decision(self, payload, schema):
        return {'candidate_question_id': payload['candidate_question_id'], 'cosine_similarity': payload['cosine_similarity'],
                'semantic_relation': 'same_criterion',
                'propagate_status': True, 'reason': '같은 확인 범위'}

    def _ptssam_round_interruption(self, payload, schema):
        key = schema['properties']['judge_key']['enum'][0]
        if not FakeGateway.interrupt:
            return {'interrupt': False, 'judge_key': key, 'question_text': '', 'reason': ''}
        return {'interrupt': True, 'judge_key': key, 'question_text': '잠깐만요, 온프레미스 GPU 용량은 어떻게 산정하셨나요?',
                'reason': '근거에 없는 용량 주장'}

    claim_plan = None   # callable(payload) -> claims list, or None for "no claims"
    select_plan = None  # callable(payload) -> {'question_id', 'reason'}; default: the first (rule-order) candidate

    def _ptssam_next_question_select(self, payload, schema):
        if FakeGateway.select_plan:
            return FakeGateway.select_plan(payload)
        return {'question_id': payload['candidates'][0]['id'], 'reason': '규칙 순서 1순위'}

    def _ptssam_round_claim_check(self, payload, schema):
        return {'claims': FakeGateway.claim_plan(payload) if FakeGateway.claim_plan else []}

    def _ptssam_round_judge_scores(self, payload, schema):
        judge = payload['judge_key']
        scores = {}
        for ind in INDICATORS:
            # 설득력 기본값은 2점 이하를 피한다(설득력 2 이하면 그 위원의 정확성은 해당 없음 — 질문과 무관한 답변).
            default = {'J1': 3, 'J2': 4, 'J3': 5, 'J4': 6, 'J5': 7} if ind == 'persuasion' else \
                {'J1': 1, 'J2': 2, 'J3': 3, 'J4': 4, 'J5': 5}
            value = FakeGateway.scores.get(ind, default)
            scores[ind] = {'score': value[judge] if isinstance(value, dict) else value, 'reason': f'{judge} {ind} 이유'}
        scores['accuracy'] = {'applicable': judge not in FakeGateway.accuracy_na, **scores['accuracy']}
        return {'judge_key': judge, 'question_id': payload['question_id'], 'scores': scores}

    def _ptssam_round_coaching(self, payload, schema):
        ref = payload['source_evidence'][0]
        return {'headline': '망분리 LLM 호출 경로', 'feedback': '결론은 좋았지만 근거 수치가 부족합니다.',
                'model_answer': '저희는 온프레미스로 처리합니다.', 'claims': ['온프레미스 처리'],
                'evidence_refs': [{**ref, 'quote': ref['quote'][:12]}]}

    def _ptssam_round_coaching_audit(self, payload, schema):
        status = FakeGateway.audit_status
        return {'status': status, 'reason': '검수', 'rewrite_instructions': '' if status == 'PASS' else '수치 근거를 빼세요',
                'checked_claims': [{'claim': c, 'supported': status == 'PASS', 'note': ''} for c in payload['claims']]}


def make_analysis(prefix=''):
    def ref(i):
        return {'file_id': 'file-rfp' if i % 2 else 'file-prop', 'source_type': 'RFP' if i % 2 else 'PROPOSAL',
                'locator': f'p.{i}', 'quote': f'근거 원문 {i}: 망분리 환경에서 외부 클라우드 호출을 금지하고 내부 GPU를 사용한다.',
                'section': f'3.{i} 보안 아키텍처'}
    questions = []
    for i in range(1, 7):
        questions.append({'id': f'{prefix}q{i}', 'expected_qa_index': 1, 'question_text': f'질문 {i}: 망분리 대응은 어떻게 하나요?',
                          'criterion_key': f'보안/세부{i}', 'purpose': '확인', 'attitude': 'NEUTRAL',
                          'asker': JUDGES[i % 5], 'expert_roles': [JUDGES[i % 5]], 'item_key': 'I1' if i < 4 else ('I2' if i < 6 else None),
                          'priority': 1 if i == 1 else 2, 'evidence_refs': [ref(i)]})
    return {'doc_namespace': 'doc:test', 'file_ids': {'RFP': 'file-rfp', 'PROPOSAL': 'file-prop'},
            'evaluation_items': [{'key': 'I1', 'name': '정보보호', 'points': 20, 'judge_key': 'J2', 'evidence_refs': []},
                                 {'key': 'I2', 'name': '데이터 아키텍처', 'points': 30, 'judge_key': 'J3', 'evidence_refs': []},
                                 {'key': 'I3', 'name': '사업 관리', 'points': None, 'judge_key': 'J1', 'evidence_refs': []}],
            'judges': [{'key': key, 'name': f'{key} 위원', 'focus': f'{key} 분야', 'base_role': role, 'item_keys': [],
                        'points': 20, 'persona_prompt': f'{key} persona'}
                       for key, role in zip(JUDGES, ['BIZ', 'TEC', 'OPS', 'QSS', 'PRF'])],
            'questions': questions, 'expected_qa_count': 1, 'evidence_count': 6}


class TrimmingTest(unittest.TestCase):
    def test_expert_guard_on_keeps_expert(self):
        scores = {'J1': 1, 'J2': 2, 'J3': 3, 'J4': 4, 'J5': 5}
        agg = aggregate_indicator_scores(scores, expert_keys=['J5'], expert_guard=True)
        self.assertEqual(agg.excluded, ('J1', 'J4'))   # highest non-expert is J4, not the expert J5
        self.assertEqual(agg.protected, ('J5',))
        self.assertEqual(agg.avg, 3.33)
        agg = aggregate_indicator_scores(scores, expert_keys=['J1', 'J5'], expert_guard=True)
        self.assertEqual((agg.excluded, agg.avg), (('J2', 'J4'), 3.0))
        agg = aggregate_indicator_scores(scores, expert_keys=['J1', 'J2', 'J3', 'J4'], expert_guard=True)
        self.assertEqual((agg.excluded, agg.avg), ((), 3.0))

    def test_d1_default_trims_experts_too(self):
        # 06 D1: 전문가 보호는 PTSSAM_SCORE_EXPERT_GUARD 로만 켠다(기본 off)
        scores = {'J1': 1, 'J2': 2, 'J3': 3, 'J4': 4, 'J5': 5}
        agg = aggregate_indicator_scores(scores, expert_keys=['J5'], expert_guard=False)
        self.assertEqual((agg.excluded, agg.protected, agg.avg), (('J1', 'J5'), (), 3.0))
        with patch.dict(os.environ, {'PTSSAM_SCORE_EXPERT_GUARD': ''}):
            self.assertEqual(aggregate_indicator_scores(scores, expert_keys=['J5']).excluded, ('J1', 'J5'))
        with patch.dict(os.environ, {'PTSSAM_SCORE_EXPERT_GUARD': 'on'}):
            self.assertEqual(aggregate_indicator_scores(scores, expert_keys=['J5']).protected, ('J5',))
        # ties: lowest picks the smaller key, highest the larger key (reproducible)
        agg = aggregate_indicator_scores({'J1': 3, 'J2': 3, 'J3': 3, 'J4': 3, 'J5': 3}, expert_keys=[])
        self.assertEqual(agg.excluded, ('J1', 'J5'))

    def test_d1_three_or_four_judges_plain_mean(self):
        agg = aggregate_indicator_scores({'J1': 2, 'J2': 6, 'J3': 10}, expert_guard=False)
        self.assertEqual((agg.excluded, agg.avg), ((), 6.0))
        agg = aggregate_indicator_scores({'J1': 2, 'J2': 6, 'J3': 10, 'J4': 4}, expert_guard=False)
        self.assertEqual((agg.excluded, agg.avg), ((), 5.5))
        from src.evaluation import InsufficientJudges
        with self.assertRaises(InsufficientJudges):
            aggregate_indicator_scores({'J1': 5, 'J2': 5}, expert_guard=False)

    def test_korean_particles(self):
        self.assertEqual(round_reports._ro(2.3), '2.3으로')
        self.assertEqual(round_reports._ro(2.4), '2.4로')
        self.assertEqual(round_reports.josa('대응태도', '이', '가'), '대응태도가')
        self.assertEqual(round_reports.josa('설득력', '이', '가'), '설득력이')


class ScaleTest(unittest.TestCase):
    def test_round_half_up_to_integer(self):
        from src.evaluation import round_half_up_int
        self.assertEqual([round_half_up_int(v) for v in (5.5, 5.4, 6.5, 7.4999, 1.0, 9.5)], [6, 5, 7, 7, 1, 10])

    def test_judge_score_schema_bounds(self):
        validator = Draft202012Validator(round_reports.JUDGE_INDICATOR_SCHEMA)
        def scores(value):
            cells = {ind: {'score': value, 'reason': 'r'} for ind in INDICATORS}
            cells['accuracy']['applicable'] = True
            return {'judge_key': 'J1', 'question_id': 'q', 'scores': cells}
        self.assertTrue(validator.is_valid(scores(1)) and validator.is_valid(scores(10)))
        self.assertFalse(validator.is_valid(scores(0)))
        self.assertFalse(validator.is_valid(scores(11)))
        self.assertFalse(validator.is_valid(scores(5.5)))

    def test_lowest_indicator_uses_displayed_integers_and_fixed_order(self):
        def indicators(**values):
            return {ind: {'avg': values.get(ind), 'delta': None} for ind in INDICATORS}
        self.assertEqual(round_reports.lowest_indicator(indicators(accuracy=5, logic=3, persuasion=3, attitude=4)), 'logic')
        self.assertEqual(round_reports.lowest_indicator(indicators(accuracy=3, logic=3, persuasion=3, attitude=4)), 'accuracy')
        self.assertEqual(round_reports.lowest_indicator(indicators(accuracy=8, logic=7, persuasion=9, attitude=7)), 'logic')
        self.assertIsNone(round_reports.lowest_indicator({}))

    def test_converted_legacy_report_recomputes_lowest_on_tied_integers(self):
        legacy = {'round_no': 1, 'lowest_indicator': 'persuasion',   # picked by exact 1–5 values (1.6 < 1.7)
                  'indicators': {'accuracy': {'avg': 3.0, 'delta': None}, 'logic': {'avg': 1.7, 'delta': None},
                                 'persuasion': {'avg': 1.6, 'delta': None}, 'attitude': {'avg': 2.5, 'delta': None}},
                  'item_table': [], 'questions': []}
        upgraded = round_reports.upgrade_report_scale(legacy)   # 1.7×2 = 3.4 → 3, 1.6×2 = 3.2 → 3: tie
        self.assertEqual((upgraded['indicators']['logic']['avg'], upgraded['indicators']['persuasion']['avg']), (3, 3))
        self.assertEqual(upgraded['lowest_indicator'], 'logic')
        stored_new = {**upgraded, 'scale': 10, 'lowest_indicator': 'persuasion'}   # saved earlier with exact tie-break
        self.assertEqual(round_reports.normalize_report(stored_new)['lowest_indicator'], 'logic')

    def test_legacy_score_phrases_in_texts_are_converted(self):
        legacy = {'round_no': 1, 'indicators': {ind: {'avg': 2.3, 'delta': None} for ind in INDICATORS},
                  'item_table': [], 'weakest_note': '정보보호 항목의 정확성 2.3, 설득력 2.4로 이번 회차에서 가장 약합니다',
                  'gap_findings': ['동시 접속 300명 기준 — 해명 부족 (정확성 2.3, 원문과 다른 주장 1건)'],
                  'questions': [{'question_id': 'q', 'avg': {ind: 2.3 for ind in INDICATORS},
                                 'feedback': '정확성은 2점, 대응 태도: 4. 파일럿은 200명 기준 2.4초, 정답률 87%입니다.',
                                 'model_answer': '정확성 87% 기준을 넘깁니다.',
                                 'scores': {'accuracy': {'by_judge': {'J1': 2}, 'excluded': [], 'protected': [], 'avg': 2.3,
                                                         'reason': '논리성 3점 수준', 'reasons': {'J1': '설득력 1.5'}}}}]}
        up = round_reports.upgrade_report_scale(legacy)
        self.assertEqual(up['gap_findings'], ['동시 접속 300명 기준 — 해명 부족 (정확성 5, 원문과 다른 주장 1건)'])
        question = up['questions'][0]
        self.assertEqual(question['feedback'], '정확성은 4점, 대응 태도: 8. 파일럿은 200명 기준 2.4초, 정답률 87%입니다.')
        self.assertEqual(question['model_answer'], '정확성 87% 기준을 넘깁니다.')   # not a score → untouched
        self.assertEqual(question['scores']['accuracy']['reason'], '논리성 6점 수준')
        self.assertEqual(question['scores']['accuracy']['reasons'], {'J1': '설득력 3'})
        score_decimal = r'(정확성|논리성|설득력|대응태도)\s*(은|는|이|가|:)?\s*\d+\.\d'
        self.assertNotRegex(json.dumps(up, ensure_ascii=False), score_decimal)

    def test_threshold_edges(self):
        def report(round_no, accuracy):
            return ({'id': f'r{round_no}', 'state': {}}, {'round_no': round_no, 'questions': [
                {'question_id': 'q1', 'title': 't', 'judge_key': 'J1', 'item_key': None,
                 'thread': [{'kind': 'QUESTION', 'text': '질문'}], 'avg': {'accuracy': accuracy, 'logic': 8, 'persuasion': 8, 'attitude': 8}}]})
        self.assertEqual(round_reports.frequent_low([report(1, 6), report(2, 6)], {}, {}), [])          # 6 is not low
        self.assertEqual(round_reports.frequent_low([report(1, 5), report(2, 5)], {}, {})[0]['low_indicators'], ['accuracy'])
        def gap_question(accuracy, contradicted=0):
            return {'no': 1, 'title': 't', 'gap': {'requirement': '요구'}, 'avg': {'accuracy': accuracy},
                    'claim_summary': {'contradicted': contradicted}}
        self.assertEqual(round_reports.gap_overview([gap_question(6)])['gap_summary']['resolved'], 0)
        self.assertEqual(round_reports.gap_overview([gap_question(7)])['gap_summary']['resolved'], 1)
        self.assertEqual(round_reports.gap_overview([gap_question(9, contradicted=1)])['gap_summary']['resolved'], 0)
        self.assertIn('(정확성 7)', round_reports.gap_overview([gap_question(7)])['gap_findings'][0])


class PoolOrderTest(unittest.TestCase):
    @staticmethod
    def pool(groups=3, per_group=4, priority_of=lambda g, i: 1 if i < 2 else 2):
        ref = {'file_id': 'f', 'source_type': 'RFP', 'locator': 'p.1', 'quote': '근거'}
        questions = [{'id': f'g{g}-{i}', 'expected_qa_index': g, 'question_text': f'Q{g}-{i}', 'criterion_key': f'c{g}/d{i}',
                      'asker': 'J1', 'expert_roles': ['J1'], 'priority': priority_of(g, i), 'evidence_refs': [ref]}
                     for g in range(1, groups + 1) for i in range(per_group)]   # stored grouped by expected Q&A
        questions.append({**questions[0], 'id': 'ungrounded', 'evidence_refs': []})
        return rounds._pool_questions({'questions': questions}, JUDGES)

    def test_interleaves_expected_qa_groups_within_each_priority_band(self):
        items = self.pool()
        queued = sorted((q for q in items if q['queue_score'] is not None), key=lambda q: q['queue_score'])
        self.assertEqual([q['id'] for q in queued],
                         ['g1-0', 'g2-0', 'g3-0', 'g1-1', 'g2-1', 'g3-1',      # priority 1, round-robin
                          'g1-2', 'g2-2', 'g3-2', 'g1-3', 'g2-3', 'g3-3'])     # priority 2, round-robin
        scores = [q['queue_score'] for q in queued]
        self.assertEqual(len(scores), len(set(scores)))
        self.assertTrue(all(1_000_000 <= q['queue_score'] < 2_000_000 for q in queued if q['priority'] == 1))
        self.assertIsNone(next(q for q in items if q['id'] == 'ungrounded')['queue_score'])

    def test_first_picks_cover_every_expected_qa(self):
        # Regression: a pool stored as 25×QA1, 25×QA2, … used to hand out only QA1 in a short practice.
        items = self.pool(groups=5, per_group=25, priority_of=lambda g, i: 1 if i < 8 else 2)
        store = question_store.MemoryQuestionStore()
        store.load('r', items)
        picks = [store.pop_next('r')['expected_qa_index'] for _ in range(10)]
        self.assertEqual(picks, [1, 2, 3, 4, 5, 1, 2, 3, 4, 5])


class RoundApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audio = self.tmp.name + '/audio'   # default: lab_store.data_root()/audio (next to the temp DB)
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3',
                                           'PTSSAM_VECTOR_BACKEND': 'sqlite',
                                           'PTSSAM_VECTOR_DB_PATH': self.tmp.name + '/vectors.sqlite3',
                                           'PTSSAM_FINAL_STT_MODEL': 'off',
                                           'PTSSAM_QUESTION_STORE': 'memory'})
        os.environ.pop('PTSSAM_DATA_DIR', None)
        os.environ.pop('PTSSAM_AUDIO_DIR', None)
        self.env.start()
        FakeGateway.judgment_statuses = []
        FakeGateway.status_by_question = {}
        FakeGateway.judge_gate = None
        FakeGateway.dynamic_count = 2
        FakeGateway.claim_plan = None
        FakeGateway.select_plan = None
        question_store.reset_for_tests()
        FakeGateway.scores = {}
        FakeGateway.accuracy_na = set()
        FakeGateway.audit_status = 'PASS'
        FakeGateway.interrupt = True
        FakeGateway.calls = []
        FakeGateway.requests = []
        FakeProvider.pinned = {}
        FakeProvider.registry = {}
        self.patches = [patch.object(rounds, 'configured_gateway', FakeGateway),
                        patch.object(round_reports, 'configured_gateway', FakeGateway),
                        patch.object(rounds, 'configured_embedding_provider', FakeProvider),
                        patch.object(round_reports, 'configured_embedding_provider', FakeProvider),
                        patch.object(rounds, '_spawn', lambda target, *args: target(*args)),
                        # Never reach the real TTS (web_demo would load .env and call OpenAI).
                        patch.object(rounds, '_synthesize', self.fake_tts)]
        self.tts_calls = []
        rounds._prefetched.clear()
        for item in self.patches:
            item.start()
        app = FastAPI()
        app.middleware('http')(auth_middleware)
        app.include_router(auth_router)
        app.include_router(rounds.router)
        app.include_router(round_reports.router)
        self.a, self.b = TestClient(app), TestClient(app)
        for client, email in ((self.a, 'a@example.com'), (self.b, 'b@example.com')):
            self.assertEqual(client.post('/api/auth/register', json={'email': email, 'password': 'correct horse battery staple'}).status_code, 200)
        self.owner = self.a.get('/api/auth/me').json()['user']['id']
        self.project_id = self.make_project(make_analysis())

    def fake_tts(self, text, judge_key):
        self.tts_calls.append((text, judge_key, threading.current_thread().name))
        return b'mp3'

    def settle(self):
        for round_id in list(rounds._bg_futures):
            self.assertTrue(rounds.wait_background(round_id, timeout=10))

    def tearDown(self):
        if FakeGateway.judge_gate is not None:
            FakeGateway.judge_gate.set()
        self.settle()
        rounds.wait_prefetch(10)   # queued TTS prefetches must finish while _synthesize is still faked
        for item in self.patches:
            item.stop()
        self.a.close(); self.b.close()
        self.env.stop()
        self.tmp.cleanup()

    def make_project(self, analysis, status='READY'):
        project_id = str(uuid.uuid4())
        lab_store.seed_project(project_id, title='테스트 제안', owner_id=self.owner, status=status, analysis=analysis)
        lab_store.seed_file(project_id, 'file-rfp', 'RFP', 'RFP_원문.pdf', 10, '/dev/null')
        return project_id

    def start(self):
        response = self.a.post(f'/api/proposals/{self.project_id}/rounds')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def answer(self, rid, turn_id, text='답변입니다. 온프레미스로 처리합니다.', audio=None):
        files = {'audio': ('a.webm', audio, 'audio/webm')} if audio else None
        response = self.a.post(f'/api/rounds/{rid}/answer', data={'turn_id': turn_id, 'transcript': text, 'duration_sec': '12.5'},
                               files=files)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        if body['turn'] is not None or body.get('judgment_pending'):
            self.assertIsNone(body['judgment'])
        return body

    def judgment_of(self, rid, turn_id):
        self.settle()
        return next(t for t in self.a.get(f'/api/rounds/{rid}').json()['turns'] if t['id'] == turn_id)['judgment']

    def test_start_requires_ready_proposal(self):
        pid = self.make_project(make_analysis('x'), status='ANALYZING')
        self.assertEqual(self.a.post(f'/api/proposals/{pid}/rounds').status_code, 409)

    def test_full_flow_interruption_return_continue_and_report(self):
        started = self.start()
        self.assertEqual((started['round_no'], started['time_limit_sec']), (1, 1800))
        self.assertEqual(len(started['judges']), 5)
        first = started['turn']
        self.assertEqual((first['kind'], first['question_no'], first['judge_key']), ('QUESTION', 1, 'J2'))
        rid = started['round_id']
        result = self.answer(rid, first['turn_id'], audio=b'webm-bytes')
        self.assertTrue(result['judgment_pending'])
        self.assertIn('total_ms', result['timing'])
        self.assertFalse(result['ended'])
        self.assertEqual(self.judgment_of(rid, first['turn_id'])['status'], 'complete')
        second = result['turn']
        self.assertEqual(second['question_no'], 2)
        # Audio is stored per turn and downloadable by the owner only.
        listed = [t['id'] for t in self.a.get(f'/api/rounds/{rid}').json()['turns'] if (t['answer'] or {}).get('audio_file')]
        self.assertEqual(listed, [first['turn_id']])   # dashboard "녹음 듣기" contract
        audio = self.a.get(f"/api/rounds/{rid}/turns/{first['turn_id']}/audio")
        self.assertEqual((audio.status_code, audio.content), (200, b'webm-bytes'))
        self.assertTrue(os.path.isfile(f"{self.audio}/{rid}/{first['turn_id']}.webm"))

        check = lambda body: self.a.post(f'/api/rounds/{rid}/interrupt-check', json=body).json()
        before = len(FakeGateway.calls)
        self.assertEqual(check({'turn_id': second['turn_id'], 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 5}), {'interrupt': False})
        self.assertEqual(check({'turn_id': second['turn_id'], 'partial_transcript': '짧은 답변', 'elapsed_sec': 20}), {'interrupt': False})
        self.assertEqual(len(FakeGateway.calls), before, 'guards must not call Luna')
        hit = check({'turn_id': second['turn_id'], 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 15})
        self.assertTrue(hit['interrupt'])
        interruption = hit['turn']
        self.assertEqual(set(interruption), {'turn_id', 'kind', 'judge_key', 'text', 'reason'})
        self.assertEqual(interruption['kind'], 'INTERRUPTION')
        self.assertNotEqual(interruption['judge_key'], second['judge_key'])
        # Answering the interrupted turn now is out of order.
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/answer', data={'turn_id': second['turn_id'], 'transcript': 'x'}).status_code, 409)
        after = self.answer(rid, interruption['turn_id'], 'GPU 용량은 동시 사용자 기준으로 산정했습니다.')
        self.assertIsNone(after['turn'])
        self.assertEqual(after['pending_return'], {'turn_id': second['turn_id'], 'judge_key': second['judge_key'],
                                                   'question_no': 2, 'interruption_turn_id': interruption['turn_id'],
                                                   'interruption_judge_key': interruption['judge_key']})
        # Reload contract (round.js resume): judges, `turn`/current_turn_id and pending_return from GET.
        reload = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual(len(reload['judges']), 5)
        self.assertIsNone(reload['turn'])
        self.assertIsNone(reload['current_turn_id'])
        self.assertEqual(reload['pending_return'], after['pending_return'])
        self.assertEqual(after['counts'], {'questions': 2, 'followups': 0, 'interruptions': 1})
        resumed = self.a.post(f'/api/rounds/{rid}/return', json={'choice': 'continue'}).json()
        self.assertEqual(resumed['turn']['turn_id'], second['turn_id'])
        # Max one interruption per question.
        self.assertEqual(check({'turn_id': second['turn_id'], 'partial_transcript': LONG_PARTIAL * 2, 'elapsed_sec': 40}), {'interrupt': False})
        reload = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual((reload['turn'], reload['current_turn_id'], reload['pending_return']),
                         (resumed['turn'], second['turn_id'], None))
        self.assertEqual(reload['turns'][-1]['kind'], 'INTERRUPTION')  # the last turn is NOT the one to resume
        third = self.answer(rid, second['turn_id'], '이어서, 외부 API 호출은 없습니다.')
        state = self.a.get(f'/api/rounds/{rid}').json()
        resumed_turn = next(t for t in state['turns'] if t['id'] == second['turn_id'])
        self.assertIn(LONG_PARTIAL, resumed_turn['answer']['transcript'])
        self.assertIn('이어서', resumed_turn['answer']['transcript'])
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/return', json={'choice': 'next'}).status_code, 409)

        ended = self.a.post(f'/api/rounds/{rid}/end', json={'duration_sec': 321, 'reason': 'user'}).json()
        self.assertEqual(ended['summary'], {'questions': 3, 'followups': 0, 'interruptions': 1, 'duration_sec': 321.0})
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/answer', data={'turn_id': third['turn']['turn_id'], 'transcript': 'x'}).status_code, 409)
        report = self.a.get(f'/api/rounds/{rid}/report')
        self.assertEqual(report.status_code, 200, report.text)
        report = report.json()
        self.assertEqual(set(report), {'round_no', 'date', 'duration_sec', 'counts', 'indicators', 'lowest_indicator',
                                       'item_table', 'weakest_note', 'questions', 'end_reason', 'answered_count',
                                       'claim_summary', 'gap_summary', 'gap_findings', 'scale',
                                       # 11.18 시안: RFP 환산 점수 · 회차 모드 · 심사위원별 결과
                                       'rfp_score', 'rfp_threshold', 'mode', 'judge_results'})
        # Ended with q3 on screen: the unanswered question is not evaluated or counted.
        self.assertEqual((report['end_reason'], report['answered_count']), ('user', 2))
        self.assertEqual(report['counts'], {'questions': 2, 'followups': 0, 'interruptions': 1})
        self.assertEqual(len(report['questions']), 2)   # the unanswered third question is not scored
        q2 = next(q for q in report['questions'] if q['question_id'] == 'q2')
        self.assertEqual(q2['interruption_count'], 1)
        self.assertEqual([e['kind'] for e in q2['thread']], ['QUESTION', 'ANSWER', 'INTERRUPTION', 'ANSWER', 'ANSWER'])
        accuracy = q2['scores']['accuracy']
        # 06 D1(전문가 보호 기본 off): 5명이면 최저 J1·최고 J5를 1개씩 제외. 이유는 평균에 가장 가까운 J3의 것.
        self.assertEqual(accuracy['by_judge'], {'J1': 1, 'J2': 2, 'J3': 3, 'J4': 4, 'J5': 5})
        self.assertEqual((accuracy['excluded'], accuracy['protected'], accuracy['avg']), (['J1', 'J5'], [], 3))
        self.assertEqual(accuracy['reason'], 'J3 accuracy 이유')
        self.assertEqual(q2['audit'], {'status': 'PASSED', 'revisions': 0})
        self.assertEqual(q2['title'], '망분리 LLM 호출 경로')
        self.assertTrue(q2['model_answer'])
        self.assertEqual(set(q2['evidence'][0]), {'file_id', 'file_name', 'locator', 'section', 'quote'})
        rfp_evidence = [e for e in report['questions'][0]['evidence'] + report['questions'][1]['evidence'] if e['file_id'] == 'file-rfp']
        self.assertTrue(rfp_evidence)
        self.assertTrue(all(e['file_name'] == 'RFP_원문.pdf' and e['section'] for e in rfp_evidence), rfp_evidence)
        self.assertEqual(report['indicators']['accuracy'], {'avg': 3.0, 'delta': None})
        self.assertEqual(report['item_table'][0]['item_key'], 'I1')
        self.assertEqual(report['item_table'][0]['question_count'], 2)
        self.assertEqual(report['item_table'][0]['judge_name'], 'J2 위원')
        self.assertIn('정보보호 항목의', report['weakest_note'])
        final = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual((final['status'], final['report_progress']), ('REPORTED', 100))

    def test_return_next_judges_partial_and_moves_on(self):
        started = self.start()
        rid, first = started['round_id'], started['turn']
        hit = self.a.post(f'/api/rounds/{rid}/interrupt-check',
                          json={'turn_id': first['turn_id'], 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 9}).json()
        self.answer(rid, hit['turn']['turn_id'], '용량은 추후 확인하겠습니다.')
        moved = self.a.post(f'/api/rounds/{rid}/return', json={'choice': 'next'}).json()
        self.assertTrue(moved['judgment_pending'])
        self.assertEqual(self.judgment_of(rid, first['turn_id'])['status'], 'complete')   # partial judged async
        self.assertEqual(FakeGateway.calls.count('ptssam_dynamic_question_batch'), 0)
        self.assertNotEqual(moved['turn']['turn_id'], first['turn_id'])
        self.assertEqual(moved['turn']['question_no'], 2)

    def test_answer_returns_next_question_without_waiting_for_the_judge(self):
        FakeGateway.judge_gate = threading.Event()
        started = self.start()
        rid = started['round_id']
        began = time.perf_counter()
        result = self.answer(rid, started['turn']['turn_id'])
        self.assertLess(time.perf_counter() - began, 2)
        self.assertEqual((result['judgment'], result['judgment_pending']), (None, True))
        self.assertEqual(result['turn']['question_no'], 2)
        state = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual((state['turns'][0]['judgment_status'], state['pending_judgments']), ('pending', 1))
        FakeGateway.judge_gate.set()
        self.assertEqual(self.judgment_of(rid, started['turn']['turn_id'])['status'], 'complete')
        state = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual((state['turns'][0]['judgment_status'], state['pending_judgments']), ('done', 0))
        self.assertEqual(state['question_status']['q1'], 'complete')

    def test_incomplete_judgment_queues_followups_that_are_asked_next(self):
        FakeGateway.status_by_question = {'q1': 'incomplete'}
        started = self.start()
        rid = started['round_id']
        result = self.answer(rid, started['turn']['turn_id'])
        self.assertEqual(result['turn']['kind'], 'QUESTION')     # q2 right away; follow-ups land later
        self.settle()
        state = rounds.get_round(rid, self.owner)['state']
        queued = [q for q in state['questions'] if q.get('origin') == 'DYNAMIC']
        self.assertEqual(len(queued), 2)
        self.assertTrue(all(q['asker'] == 'J2' and q['parent_question_id'] == 'q1' and q['item_key'] == 'I1'
                            and q['expert_roles'] == ['J2'] for q in queued))
        nxt = self.answer(rid, result['turn']['turn_id'])['turn']
        # Boosted: the first generated follow-up beats every remaining pool question.
        self.assertEqual((nxt['kind'], nxt['judge_key'], nxt['question_no']), ('FOLLOWUP', 'J2', 1))
        self.assertEqual(nxt['text'], queued[0]['question_text'])

    def test_two_failures_block_the_criterion_for_this_round(self):
        FakeGateway.status_by_question = {'q1': 'incomplete'}
        started = self.start()
        rid = started['round_id']
        second = self.answer(rid, started['turn']['turn_id'])['turn']
        self.settle()
        follow = self.answer(rid, second['turn_id'])['turn']
        self.assertEqual(follow['kind'], 'FOLLOWUP')
        state = rounds.get_round(rid, self.owner)['state']
        follow_qid = next(t['question_id'] for t in state['turns'] if t['id'] == follow['turn_id'])
        FakeGateway.status_by_question[follow_qid] = 'incomplete'   # second failure on 보안/세부1
        nxt = self.answer(rid, follow['turn_id'])['turn']
        self.settle()
        state = rounds.get_round(rid, self.owner)['state']
        self.assertEqual(state['failure_counts']['보안/세부1'], 2)
        self.assertEqual(FakeGateway.calls.count('ptssam_dynamic_question_batch'), 1)  # no follow-ups once blocked
        # The other queued 보안/세부1 follow-up is never handed out again this round.
        remaining = [q['id'] for q in state['questions'] if q.get('origin') == 'DYNAMIC' and q['id'] != follow_qid]
        asked = []
        while nxt:
            asked.append(next(t['question_id'] for t in rounds.get_round(rid, self.owner)['state']['turns']
                              if t['id'] == nxt['turn_id']))
            nxt = self.answer(rid, nxt['turn_id'])['turn']
        self.assertFalse(set(remaining) & set(asked))
        self.assertEqual(set(asked), {'q3', 'q4', 'q5', 'q6'})

    def test_start_prefetches_first_question_synchronously(self):
        started = self.start()
        first = make_analysis()['questions'][0]
        self.assertEqual(self.tts_calls[0][:2], (first['question_text'], 'J2'))
        self.assertNotIn('round-tts', self.tts_calls[0][2])   # done before the response
        rounds._TTS_POOL.submit(lambda: None).result()
        time.sleep(0.05)
        texts = [call[0] for call in self.tts_calls]
        self.assertEqual(texts[1:3], [make_analysis()['questions'][1]['question_text'],
                                      make_analysis()['questions'][2]['question_text']])   # the next two
        self.assertEqual(len(texts), len(set(texts)))           # no duplicate synthesis
        self.assertEqual(started['turn']['text'], first['question_text'])

    def test_final_transcript_is_used_for_judgment_and_report(self):
        def slow_final(data):
            time.sleep(0.2)
            return '최종 전사: 온프레미스 GPU로만 처리합니다.'
        with patch.dict(os.environ, {'PTSSAM_FINAL_STT_MODEL': 'faster-whisper'}), \
             patch.object(rounds, '_final_transcript', slow_final):
            started = self.start()
            rid = started['round_id']
            began = time.perf_counter()
            self.answer(rid, started['turn']['turn_id'], text='라이브 전사', audio=b'webm')
            self.assertLess(time.perf_counter() - began, 0.2, 'final STT must not block the answer')
            # End right away: the report waits for the pending judgment job (which runs the STT first).
            self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
            report = self.a.get(f'/api/rounds/{rid}/report').json()
            answer = next(e for e in report['questions'][0]['thread'] if e['kind'] == 'ANSWER')
            self.assertEqual(answer['text'], '최종 전사: 온프레미스 GPU로만 처리합니다.')
            judged = [p for name, _, p in FakeGateway.requests if name == 'ptssam_answer_judgment']
            self.assertEqual(judged[0]['answer_transcript'], '최종 전사: 온프레미스 GPU로만 처리합니다.')
            state = rounds.get_round(rid, self.owner)['state']
            self.assertEqual(state['turns'][0]['answer']['live_transcript'], '라이브 전사')
            self.assertEqual(state['turns'][0]['judgment']['status'], 'complete')

    def test_term_dictionary_hotwords_correction_and_judge_context(self):
        # 용어 사전: 최종 STT에 힌트로 넘기고, 전사를 교정해 채점하며(원문은 남김), 판정 입력에 사전을 넣는다.
        term_dictionary.save_auto_terms(self.project_id, [
            {'term': 'SER-004', 'kind': 'id', 'freq': 3, 'score': 9.0},
            {'term': '레이크하우스', 'kind': 'noun', 'freq': 5, 'score': 5.0}], ['레이크하우스', '요구를'])
        seen = {}
        raw = '레이크 하우스는 에스이알 공공사 요구를 충족합니다.'

        def final(data, hotwords=None):
            seen['hotwords'] = hotwords
            return raw
        with patch.dict(os.environ, {'PTSSAM_FINAL_STT_MODEL': 'faster-whisper', 'PTSSAM_STT_HOTWORDS': 'on'}), \
             patch.object(rounds, '_final_transcript', final):
            started = self.start()
            rid = started['round_id']
            self.answer(rid, started['turn']['turn_id'], text='라이브 전사', audio=b'webm')
            self.settle()
            self.assertEqual(seen['hotwords'], ['SER-004', '레이크하우스'])
            answer = rounds.get_round(rid, self.owner)['state']['turns'][0]['answer']
            self.assertEqual(answer['transcript'], '레이크하우스는 SER-004 요구를 충족합니다.')
            self.assertEqual(answer['raw_transcript'], raw)
            self.assertEqual([c['kind'] for c in answer['stt_corrections']], ['spacing', 'spelled'])
            self.assertEqual(answer['live_transcript'], '라이브 전사')
            judged = [(prompt, p) for name, prompt, p in FakeGateway.requests if name == 'ptssam_answer_judgment']
            self.assertEqual(judged[0][1]['answer_transcript'], '레이크하우스는 SER-004 요구를 충족합니다.')
            self.assertEqual(judged[0][1]['term_dictionary'], ['SER-004', '레이크하우스'])
            self.assertIn('term_dictionary', judged[0][0])
            snap = self.a.get(f'/api/rounds/{rid}').json()['turns'][0]['answer']
            self.assertEqual(snap['raw_transcript'], raw)
            self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
            report = self.a.get(f'/api/rounds/{rid}/report').json()
        entry = next(e for e in report['questions'][0]['thread'] if e['kind'] == 'ANSWER')
        self.assertEqual((entry['text'], entry['raw_text']), ('레이크하우스는 SER-004 요구를 충족합니다.', raw))
        # 힌트는 기본으로 꺼져 있다(교정은 켜짐): 사전이 있어도 한 인자로 호출한다.
        with patch.dict(os.environ, {'PTSSAM_FINAL_STT_MODEL': 'faster-whisper'}), \
             patch.object(rounds, '_final_transcript', lambda data: raw):
            started = self.start()
            self.answer(started['round_id'], started['turn']['turn_id'], text='라이브', audio=b'webm')
            self.settle()
            answer = rounds.get_round(started['round_id'], self.owner)['state']['turns'][0]['answer']
        self.assertEqual(answer['transcript'], '레이크하우스는 SER-004 요구를 충족합니다.')
        # 사전이 없는 제안은 예전처럼 힌트 없이 한 인자로 호출하고, 판정 입력에도 사전 필드가 없다.
        other = self.make_project(make_analysis())
        self.project_id = other
        FakeGateway.requests = []
        with patch.dict(os.environ, {'PTSSAM_FINAL_STT_MODEL': 'faster-whisper'}), \
             patch.object(rounds, '_final_transcript', lambda data: '그대로 둡니다'):
            started = self.start()
            self.answer(started['round_id'], started['turn']['turn_id'], text='라이브', audio=b'webm')
            self.settle()
            answer = rounds.get_round(started['round_id'], self.owner)['state']['turns'][0]['answer']
        self.assertEqual(answer['transcript'], '그대로 둡니다')
        self.assertNotIn('raw_transcript', answer)
        judged = [p for name, _, p in FakeGateway.requests if name == 'ptssam_answer_judgment']
        self.assertNotIn('term_dictionary', judged[0])

    def test_report_waits_for_pending_judgments(self):
        FakeGateway.judge_gate = threading.Event()
        started = self.start()
        rid = started['round_id']
        self.answer(rid, started['turn']['turn_id'])
        threading.Timer(0.3, FakeGateway.judge_gate.set).start()
        began = time.perf_counter()
        self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})   # report runs synchronously in tests
        self.assertGreaterEqual(time.perf_counter() - began, 0.25)
        self.assertEqual(self.a.get(f'/api/rounds/{rid}/report').status_code, 200)
        state = rounds.get_round(rid, self.owner)['state']
        self.assertEqual(state['turns'][0]['judgment_status'], 'done')

    def test_report_transcribes_parts_left_pending(self):
        with patch.dict(os.environ, {'PTSSAM_FINAL_STT_MODEL': 'faster-whisper'}), \
             patch.object(rounds, '_background', lambda *args, **kwargs: None), \
             patch.object(rounds, '_final_transcript', lambda data: '파일에서 다시 전사' if data == b'webm' else ''):
            started = self.start()
            rid = started['round_id']
            self.answer(rid, started['turn']['turn_id'], text='라이브', audio=b'webm')   # job "lost" (e.g. restart)
            self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
            report = self.a.get(f'/api/rounds/{rid}/report').json()
        answer = next(e for e in report['questions'][0]['thread'] if e['kind'] == 'ANSWER')
        self.assertEqual(answer['text'], '파일에서 다시 전사')

    def test_similar_pool_question_is_propagated(self):
        analysis = make_analysis()
        q1, q4 = analysis['questions'][0], analysis['questions'][3]
        q4['criterion_key'] = '보안/세부1-유사'  # same parent criterion '보안'
        project_id = self.make_project(analysis)
        shared = tuple([0.0] * 63 + [1.0])
        FakeProvider.pinned = {q1['question_text']: shared, q4['question_text']: shared}
        store = LocalVectorStore(os.environ['PTSSAM_VECTOR_DB_PATH'], namespace=f'pq:{project_id}', model_id='fake-embed', dimensions=64)
        store.upsert_many([(q['id'], FakeProvider().embed([q['question_text']])[0].vector,
                            {'question_id': q['id'], 'criterion_key': q['criterion_key'], 'question_text': q['question_text']})
                           for q in analysis['questions']])
        started = self.a.post(f'/api/proposals/{project_id}/rounds').json()
        rid = started['round_id']
        result = self.answer(rid, started['turn']['turn_id'])
        self.assertEqual(result['propagations'], [])   # nothing on the request path
        self.settle()
        state = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual(state['question_status']['q4'], 'complete')
        self.assertEqual([p['question_id'] for p in state['propagations'] if p['propagated']], ['q4'])
        # q4 is never handed out afterwards.
        turn, asked = result['turn'], []
        while turn:
            asked.append(turn['text'])
            turn = self.answer(rid, turn['turn_id'])['turn']
            self.settle()
        self.assertNotIn(q4['question_text'], asked)

    def test_early_end_reports_only_answered_questions(self):
        FakeGateway.judge_gate = threading.Event()   # judgments still pending when the user ends
        started = self.start()
        rid = started['round_id']
        second = self.answer(rid, started['turn']['turn_id'])['turn']
        third = self.answer(rid, second['turn_id'])['turn']          # q3 asked, never answered
        threading.Timer(0.2, FakeGateway.judge_gate.set).start()
        ended = self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user', 'duration_sec': 95})
        self.assertEqual(ended.status_code, 200)
        report = self.a.get(f'/api/rounds/{rid}/report').json()
        self.assertEqual([q['question_id'] for q in sorted(report['questions'], key=lambda q: q['no'])], ['q1', 'q2'])
        self.assertNotIn(third['text'], json.dumps(report, ensure_ascii=False))
        self.assertEqual((report['end_reason'], report['answered_count'], report['duration_sec']), ('user', 2, 95.0))
        self.assertEqual(report['counts'], {'questions': 2, 'followups': 0, 'interruptions': 0})
        empty = [row for row in report['item_table'] if row['question_count'] == 0]
        self.assertTrue(empty and all(row[ind] is None for row in empty for ind in INDICATORS))   # shown as "—"
        state = rounds.get_round(rid, self.owner)['state']
        self.assertTrue(all(t['judgment_status'] == 'done' for t in state['turns'] if t['answer']))  # waited

    def test_early_end_during_interruption_counts_the_partial_answer(self):
        started = self.start()
        rid, first = started['round_id'], started['turn']
        hit = self.a.post(f'/api/rounds/{rid}/interrupt-check',
                          json={'turn_id': first['turn_id'], 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 12}).json()
        self.assertTrue(hit['interrupt'])
        # Ended while the interruption question is on screen (unanswered).
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'}).status_code, 200)
        report = self.a.get(f'/api/rounds/{rid}/report').json()
        self.assertEqual(report['answered_count'], 1)
        thread = report['questions'][0]['thread']
        self.assertEqual([e['kind'] for e in thread], ['QUESTION', 'ANSWER'])   # unanswered interruption dropped
        self.assertEqual(thread[1]['text'], LONG_PARTIAL)
        self.assertEqual(report['questions'][0]['interruption_count'], 0)

    def test_early_end_during_pending_return(self):
        started = self.start()
        rid, first = started['round_id'], started['turn']
        hit = self.a.post(f'/api/rounds/{rid}/interrupt-check',
                          json={'turn_id': first['turn_id'], 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 12}).json()
        self.assertTrue(self.answer(rid, hit['turn']['turn_id'], '용량은 확인 후 말씀드리겠습니다.')['pending_return'])
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'}).status_code, 200)
        report = self.a.get(f'/api/rounds/{rid}/report').json()
        self.assertEqual(report['questions'][0]['interruption_count'], 1)
        self.assertEqual(report['counts'], {'questions': 1, 'followups': 0, 'interruptions': 1})
        self.assertIsNone(self.a.get(f'/api/rounds/{rid}').json()['pending_return'])

    def test_end_without_any_answer_is_409_and_keeps_the_round(self):
        started = self.start()
        rid = started['round_id']
        response = self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('답변한 질문이 없어', response.json()['error'])
        state = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual(state['status'], 'IN_PROGRESS')
        self.assertEqual(self.a.get(f'/api/rounds/{rid}/report').status_code, 409)
        self.answer(rid, started['turn']['turn_id'])                   # still usable afterwards
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'}).status_code, 200)

    def test_round_delete_removes_followup_vectors(self):
        started = self.start()
        rid = started['round_id']
        from src.ai_eval import proposals
        with patch.object(proposals, 'delete_round_vectors') as cleanup:
            self.assertEqual(self.a.delete(f'/api/rounds/{rid}').status_code, 200)
        cleanup.assert_called_once_with(rid)
        with patch.object(proposals, 'delete_round_vectors') as cleanup:
            self.assertEqual(self.a.delete(f'/api/rounds/{rid}').status_code, 404)   # already gone: nothing to clean
        cleanup.assert_not_called()

    def test_store_is_cleaned_up_on_round_delete(self):
        started = self.start()
        rid = started['round_id']
        self.assertTrue(question_store.open_question_store().exists(rid))
        self.assertEqual(self.a.delete(f'/api/rounds/{rid}').status_code, 200)
        self.assertFalse(question_store.open_question_store().exists(rid))

    def test_store_is_rebuilt_from_sqlite_after_restart(self):
        started = self.start()
        rid = started['round_id']
        self.answer(rid, started['turn']['turn_id'])
        self.settle()
        question_store.reset_for_tests()   # e.g. app restart with the memory backend / Redis TTL expiry
        nxt = self.answer(rid, self.a.get(f'/api/rounds/{rid}').json()['turn']['turn_id'])['turn']
        self.assertEqual(nxt['text'], make_analysis()['questions'][2]['question_text'])   # q3, not q1/q2 again

    def test_unreachable_redis_fails_round_start_with_503(self):
        with patch.dict(os.environ, {'PTSSAM_QUESTION_STORE': 'redis', 'PTSSAM_REDIS_HOST': '127.0.0.1',
                                     'PTSSAM_REDIS_PORT': '1', 'PTSSAM_REDIS_PASSWORD': ''}):
            question_store.reset_for_tests()
            response = self.a.post(f'/api/proposals/{self.project_id}/rounds')
        question_store.reset_for_tests()
        self.assertEqual(response.status_code, 503)

    def run_round(self, scores):
        FakeGateway.scores = scores
        started = self.start()
        self.answer(started['round_id'], started['turn']['turn_id'])
        self.a.post(f"/api/rounds/{started['round_id']}/end", json={'reason': 'user'})
        return started['round_id'], self.a.get(f"/api/rounds/{started['round_id']}/report").json()

    def test_deltas_dashboard_and_insights(self):
        _, r1 = self.run_round({'accuracy': 4, 'logic': 4, 'persuasion': 6, 'attitude': 8})
        _, r2 = self.run_round({'accuracy': 4, 'logic': 6, 'persuasion': 6, 'attitude': 8})
        rid3, r3 = self.run_round({'accuracy': 4, 'logic': 8, 'persuasion': 6, 'attitude': 8})
        self.assertIsNone(r1['indicators']['logic']['delta'])
        self.assertEqual(r2['indicators']['logic'], {'avg': 6, 'delta': 2})
        self.assertIsInstance(r2['indicators']['logic']['avg'], int)
        self.assertIsInstance(r2['indicators']['logic']['delta'], int)
        self.assertEqual((r3['round_no'], r3['scale']), (3, 10))
        self.assertEqual(r3['lowest_indicator'], 'accuracy')
        board = self.a.get(f'/api/proposals/{self.project_id}/dashboard').json()
        self.assertEqual(set(board), {'rounds', 'trend', 'frequent_low', 'insights', 'rfp_threshold'})
        self.assertEqual([r['round_no'] for r in board['rounds']], [1, 2, 3])
        self.assertEqual(board['trend']['logic'], [4, 6, 8])
        self.assertTrue(all(isinstance(v, int) for values in board['trend'].values() for v in values))
        self.assertEqual(board['rounds'][2]['indicators']['attitude'], 8)
        low = board['frequent_low']
        self.assertEqual(len(low), 1)
        self.assertEqual((low[0]['count'], low[0]['low_indicators'], low[0]['item_name'], low[0]['judge_name']),
                         (3, ['accuracy', 'logic'], '정보보호', 'J2 위원'))
        insights = board['insights']
        self.assertIn('정확성이 3회 내내 네 지표 중 가장 낮습니다.', insights['caution'])
        self.assertTrue(any(s.startswith('정보보호 항목 질문이 3회 내내 가장 낮은 점수') and '정확성이 4점으로' in s
                            for s in insights['caution']))
        self.assertIn('논리성이 첫 회 4에서 8로 4점 올랐습니다.', insights['improve'])
        self.assertIn('대응태도는 최근 3회 연속 7점 이상을 유지하고 있습니다.', insights['keep'])
        self.assertNotRegex(json.dumps(insights, ensure_ascii=False), r'\d\.\d')   # no decimals anywhere
        latest = round_reports.proposal_latest_summary(self.project_id, self.owner)
        self.assertEqual((latest['round_id'], latest['lowest']['key'], latest['lowest']['value'], latest['lowest']['delta']),
                         (rid3, 'accuracy', 4, 0))

    def test_insufficient_judges_falls_back_to_plain_mean(self):
        # 06 D1은 응답 위원 3명 미만을 채점 실패로 본다. 위원 1~2명 연습 회차의 보고서는 실패시키지 않고 단순 평균을 쓴다.
        from src.evaluation import InsufficientJudges

        def insufficient(*args, **kwargs):
            raise InsufficientJudges('fewer than three judges')

        with patch.object(round_reports, 'aggregate_indicator_scores', insufficient):
            _, report = self.run_round({'accuracy': {'J1': 3, 'J2': 10, 'J3': 6, 'J4': 7, 'J5': 9},
                                        'logic': 6, 'persuasion': 6, 'attitude': 8})
        accuracy = report['questions'][0]['scores']['accuracy']
        self.assertEqual((accuracy['excluded'], accuracy['protected'], accuracy['avg']), ([], [], 7))   # 35/5=7

    def test_ten_point_integer_scores_default_trims_expert(self):
        # 06 D1 기본(보호 off): 전문가 J2의 최고점 10도 제외 대상 → 제외 J1(3)·J2(10), (6+7+9)/3=7.33 → 7
        _, report = self.run_round({'accuracy': {'J1': 3, 'J2': 10, 'J3': 6, 'J4': 7, 'J5': 9}})
        accuracy = report['questions'][0]['scores']['accuracy']
        self.assertEqual((accuracy['excluded'], accuracy['protected'], accuracy['avg']), (['J1', 'J2'], [], 7))

    @patch.dict(os.environ, {'PTSSAM_SCORE_EXPERT_GUARD': 'on'})
    def test_ten_point_integer_scores_keep_expert_protection(self):
        # PTSSAM_SCORE_EXPERT_GUARD=on: asker/expert J2 gives the top score 10; trimmed are the extreme NON-experts J1 (3) and J5 (9).
        _, report = self.run_round({'accuracy': {'J1': 3, 'J2': 10, 'J3': 6, 'J4': 7, 'J5': 9}})
        accuracy = report['questions'][0]['scores']['accuracy']
        self.assertEqual((accuracy['excluded'], accuracy['protected']), (['J1', 'J5'], ['J2']))
        self.assertEqual(accuracy['avg'], 8)                          # (10 + 6 + 7) / 3 = 7.67 → 8
        self.assertIsInstance(accuracy['avg'], int)
        self.assertEqual(report['questions'][0]['avg']['accuracy'], 8)
        self.assertIsInstance(report['indicators']['accuracy']['avg'], int)
        self.assertTrue(all(isinstance(row[ind], int) for row in report['item_table'] if row['question_count']
                            for ind in INDICATORS))
        self.assertIn('정보보호 항목의', report['weakest_note'])
        self.assertNotRegex(report['weakest_note'], r'\d\.\d')
        self.assertNotRegex(json.dumps({k: report[k] for k in ('weakest_note', 'gap_findings')}, ensure_ascii=False),
                            r'(정확성|논리성|설득력|대응태도)\s*(은|는|이|가|:)?\s*\d+\.\d')

    def test_v6_accuracy_not_applicable_majority_and_minority(self):
        # 과반(J1·J2·J3)이 "사실 주장 없음"이면 정확성은 해당 없음 → 점수 없이 평균에서 빠진다.
        FakeGateway.accuracy_na = {'J1', 'J2', 'J3'}
        _, report = self.run_round({'accuracy': 9, 'logic': 6, 'persuasion': 6, 'attitude': 6})
        question = report['questions'][0]
        accuracy = question['scores']['accuracy']
        self.assertTrue(accuracy['not_applicable'])
        self.assertIsNone(accuracy['avg'])
        self.assertIsNone(question['avg']['accuracy'])
        self.assertEqual(accuracy['reason'], round_reports.NA_REASON)
        self.assertEqual(question['avg']['logic'], 6)
        self.assertNotEqual(report['lowest_indicator'], 'accuracy')
        # 소수(J1)만 N/A면 나머지 위원 점수로 채점한다.
        FakeGateway.accuracy_na = {'J1'}
        _, report = self.run_round({'accuracy': {'J1': 1, 'J2': 7, 'J3': 7, 'J4': 7, 'J5': 7}})
        accuracy = report['questions'][0]['scores']['accuracy']
        self.assertNotIn('J1', accuracy['by_judge'])
        self.assertEqual(accuracy['avg'], 7)

    def test_off_topic_answer_gets_no_accuracy_score(self):
        # 12/1 dev 세션 4: 잡담 답변(설득력 1)에 무관한 한 마디가 있어 정확성 7이 나왔다 → 해당 없음이어야 한다.
        _, report = self.run_round({'accuracy': 7, 'logic': 1, 'persuasion': 1, 'attitude': 5})
        question = report['questions'][0]
        accuracy = question['scores']['accuracy']
        self.assertTrue(accuracy['not_applicable'])
        self.assertIsNone(question['avg']['accuracy'])
        self.assertEqual(accuracy['reason'], round_reports.OFF_TOPIC_REASON)
        self.assertIsNone(report['indicators']['accuracy']['avg'])
        # 설득력이 낮은 위원이 소수면 그 위원만 빠지고 나머지로 채점한다.
        _, report = self.run_round({'accuracy': {'J1': 9, 'J2': 6, 'J3': 6, 'J4': 6, 'J5': 6},
                                    'persuasion': {'J1': 2, 'J2': 6, 'J3': 6, 'J4': 6, 'J5': 6}})
        accuracy = report['questions'][0]['scores']['accuracy']
        self.assertNotIn('J1', accuracy['by_judge'])
        self.assertEqual(accuracy['avg'], 6)

    def test_session_accuracy_needs_half_of_questions_scored(self):
        def q(acc):
            return {'avg': {'accuracy': acc, 'logic': 1, 'persuasion': 1, 'attitude': 5}}
        indicators, lowest = round_reports.compose_indicators([q(7)] + [q(None)] * 7, None)
        self.assertIsNone(indicators['accuracy']['avg'])
        self.assertEqual(indicators['logic']['avg'], 1)
        self.assertNotEqual(lowest, 'accuracy')
        indicators, _ = round_reports.compose_indicators([q(7), q(5), q(None), q(None)], None)
        self.assertEqual(indicators['accuracy']['avg'], 6)

    def test_tied_integer_indicators_pick_the_first_in_order_everywhere(self):
        # logic and persuasion both show 3; exact means are logic 3.33 > persuasion 2.67 (the old exact
        # tie-break picked persuasion; the displayed integers tie, so the fixed order picks logic).
        rid, report = self.run_round({'accuracy': 8, 'attitude': 8,
                                      'logic': {'J1': 1, 'J2': 3, 'J3': 4, 'J4': 3, 'J5': 9},
                                      'persuasion': {'J1': 1, 'J2': 3, 'J3': 3, 'J4': 2, 'J5': 9}})
        self.assertEqual((report['indicators']['logic']['avg'], report['indicators']['persuasion']['avg']), (3, 3))
        self.assertEqual(report['lowest_indicator'], 'logic')
        board = self.a.get(f'/api/proposals/{self.project_id}/dashboard').json()
        self.assertEqual(board['rounds'][0]['lowest'], 'logic')
        latest = round_reports.proposal_latest_summary(self.project_id, self.owner)
        self.assertEqual((latest['lowest']['key'], latest['lowest']['value']), ('logic', 3))

    def test_legacy_five_point_report_is_converted_on_read(self):
        rid1, _ = self.run_round({'accuracy': 6, 'logic': 6, 'persuasion': 6, 'attitude': 6})
        legacy = rounds.get_report(rid1)
        legacy.pop('scale')
        legacy['indicators'] = {ind: {'avg': 3.2, 'delta': None} for ind in INDICATORS}
        for row in legacy['item_table']:
            for ind in INDICATORS:
                row[ind] = 3.75 if row['question_count'] else None
        question = legacy['questions'][0]
        question['avg'] = {ind: 3.25 for ind in INDICATORS}
        for score in question['scores'].values():
            score['by_judge'] = {judge: 4 for judge in score['by_judge']}
            score['avg'] = 3.25
        excluded = question['scores']['accuracy']['excluded']
        rounds.save_report(rid1, legacy)
        got = self.a.get(f'/api/rounds/{rid1}/report').json()
        self.assertEqual((got['scale'], got['scale_converted_from']), (10, 5))
        self.assertEqual(got['indicators']['accuracy'], {'avg': 6, 'delta': None})       # 3.2×2 = 6.4 → 6
        row = next(r for r in got['item_table'] if r['question_count'])
        self.assertEqual(row['accuracy'], 8)                                           # 3.75×2 = 7.5 → 8
        self.assertEqual(got['questions'][0]['avg']['accuracy'], 7)                     # 3.25×2 = 6.5 → 7
        self.assertEqual(set(got['questions'][0]['scores']['accuracy']['by_judge'].values()), {8})
        self.assertEqual(got['questions'][0]['scores']['accuracy']['excluded'], excluded)
        self.assertNotRegex(got['weakest_note'], r'\d\.\d')
        # The next round's delta and the dashboard compare on the same 1–10 scale.
        _, r2 = self.run_round({'accuracy': 8, 'logic': 8, 'persuasion': 8, 'attitude': 8})
        self.assertEqual(r2['indicators']['accuracy'], {'avg': 8, 'delta': 2})
        board = self.a.get(f'/api/proposals/{self.project_id}/dashboard').json()
        self.assertEqual(board['trend']['accuracy'], [6, 8])
        self.assertIsNone(rounds.get_report(rid1).get('scale'))   # stored data untouched

    def test_dashboard_with_little_data_has_empty_insights(self):
        self.run_round({})
        board = self.a.get(f'/api/proposals/{self.project_id}/dashboard').json()
        self.assertEqual(board['insights'], {'caution': [], 'improve': [], 'keep': []})
        self.assertEqual(board['frequent_low'], [])

    def test_each_judge_scores_from_its_own_perspective(self):
        self.run_round({})
        requests = [(prompt, payload) for name, prompt, payload in FakeGateway.requests if name == 'ptssam_round_judge_scores']
        self.assertEqual(sorted(p['judge_key'] for _, p in requests), JUDGES)
        owned = {'J1': ['사업 관리'], 'J2': ['정보보호'], 'J3': ['데이터 아키텍처'], 'J4': [], 'J5': []}
        for prompt, payload in requests:
            key = payload['judge_key']
            view = payload['judge_perspective']
            self.assertEqual((view['focus'], view['persona'], view['item_names']), (f'{key} 분야', f'{key} persona', owned[key]))
            # q1 is asked by J2, who is its only expert and owns item I1.
            self.assertEqual(view['is_domain_expert'], key == 'J2')
            self.assertEqual(view['asked_by_you'], key == 'J2')
            self.assertEqual(view['question_item_is_yours'], key == 'J2')
            self.assertIn(f'{key} persona', prompt)
            self.assertIn(f'담당 분야: {key} 분야', prompt)
            self.assertIn('전문가 위원' if key == 'J2' else '비전문가 위원', prompt)
        self.assertEqual(len({prompt for prompt, _ in requests}), 5)

    def test_audit_rewrites_twice_then_human_review(self):
        FakeGateway.audit_status = 'REWRITE'
        _, report = self.run_round({})
        self.assertEqual(report['questions'][0]['audit']['status'], 'HUMAN_REVIEW')
        self.assertEqual(report['questions'][0]['audit']['revisions'], 2)
        self.assertEqual(FakeGateway.calls.count('ptssam_round_coaching'), 3)
        self.assertEqual(FakeGateway.calls.count('ptssam_round_coaching_audit'), 3)

    def test_report_progress_202_and_failure(self):
        with patch.object(rounds, '_spawn', lambda target, *args: None):
            started = self.start()
            rid = started['round_id']
            self.answer(rid, started['turn']['turn_id'])
            self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'timeout'})
            pending = self.a.get(f'/api/rounds/{rid}/report')
            self.assertEqual(pending.status_code, 202)
            self.assertEqual(pending.json()['stage'], '답변을 글로 정리')
        with patch.object(round_reports, 'configured_gateway', side_effect=RuntimeError('down')):
            round_reports.run_report_job(rid, self.owner)
        failed = self.a.get(f'/api/rounds/{rid}/report')
        self.assertEqual((failed.status_code, failed.json()['status']), (409, 'REPORT_FAILED'))
        self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})   # retry
        self.assertEqual(self.a.get(f'/api/rounds/{rid}/report').status_code, 200)

    def test_other_user_gets_404_everywhere(self):
        started = self.start()
        rid, turn = started['round_id'], started['turn']['turn_id']
        self.answer(rid, turn, audio=b'x')
        b = self.b
        self.assertEqual(b.post(f'/api/proposals/{self.project_id}/rounds').status_code, 404)
        self.assertEqual(b.get(f'/api/rounds/{rid}').status_code, 404)
        self.assertEqual(b.post(f'/api/rounds/{rid}/answer', data={'turn_id': 't2', 'transcript': 'x'}).status_code, 404)
        self.assertEqual(b.post(f'/api/rounds/{rid}/interrupt-check', json={'turn_id': 't2', 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 20}).status_code, 404)
        self.assertEqual(b.post(f'/api/rounds/{rid}/return', json={'choice': 'next'}).status_code, 404)
        self.assertEqual(b.post(f'/api/rounds/{rid}/end', json={}).status_code, 404)
        self.assertEqual(b.get(f'/api/rounds/{rid}/report').status_code, 404)
        self.assertEqual(b.get(f'/api/rounds/{rid}/turns/{turn}/audio').status_code, 404)
        self.assertEqual(b.get(f'/api/proposals/{self.project_id}/dashboard').status_code, 404)
        self.assertEqual(b.delete(f'/api/rounds/{rid}').status_code, 404)
        self.assertEqual(TestClient(b.app).get(f'/api/rounds/{rid}').status_code, 401)
        self.assertEqual(self.a.delete(f'/api/rounds/{rid}').status_code, 200)
        self.assertFalse(os.path.exists(f'{self.audio}/{rid}'))
        self.assertEqual(self.a.get(f'/api/rounds/{rid}').status_code, 404)



def _redis_env():
    """Redis settings from the environment or .env (no other .env values are loaded); None if unreachable."""
    try:
        import redis
        from dotenv import dotenv_values
        values = {**dotenv_values('.env'), **os.environ}
        env = {'PTSSAM_QUESTION_STORE': 'redis', 'PTSSAM_REDIS_HOST': values.get('PTSSAM_REDIS_HOST') or '127.0.0.1',
               'PTSSAM_REDIS_PORT': str(values.get('PTSSAM_REDIS_PORT') or '6379'),
               'PTSSAM_REDIS_PASSWORD': values.get('PTSSAM_REDIS_PASSWORD') or '',
               'PTSSAM_REDIS_PREFIX': f'ptssam-test-{uuid.uuid4().hex[:8]}'}
        redis.Redis(host=env['PTSSAM_REDIS_HOST'], port=int(env['PTSSAM_REDIS_PORT']),
                    password=env['PTSSAM_REDIS_PASSWORD'] or None, socket_connect_timeout=1).ping()
        return env
    except Exception:
        return None


REDIS_ENV = _redis_env()


@unittest.skipUnless(REDIS_ENV, 'Redis is not reachable')
class RedisRoundTest(RoundApiTest):
    """The whole round API suite again, on the Redis backend (unique key prefix, cleaned up)."""

    def setUp(self):
        super().setUp()
        self.redis_env = patch.dict(os.environ, REDIS_ENV)
        self.redis_env.start()
        question_store.reset_for_tests()

    def tearDown(self):
        store = question_store.open_question_store()
        super().tearDown()
        keys = store._r.keys(REDIS_ENV['PTSSAM_REDIS_PREFIX'] + ':*')
        if keys:
            store._r.delete(*keys)
        self.redis_env.stop()
        question_store.reset_for_tests()

    def test_early_end_reports_only_answered_questions(self):
        FakeGateway.judge_gate = threading.Event()   # judgments still pending when the user ends
        started = self.start()
        rid = started['round_id']
        second = self.answer(rid, started['turn']['turn_id'])['turn']
        third = self.answer(rid, second['turn_id'])['turn']          # q3 asked, never answered
        threading.Timer(0.2, FakeGateway.judge_gate.set).start()
        ended = self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user', 'duration_sec': 95})
        self.assertEqual(ended.status_code, 200)
        report = self.a.get(f'/api/rounds/{rid}/report').json()
        self.assertEqual([q['question_id'] for q in sorted(report['questions'], key=lambda q: q['no'])], ['q1', 'q2'])
        self.assertNotIn(third['text'], json.dumps(report, ensure_ascii=False))
        self.assertEqual((report['end_reason'], report['answered_count'], report['duration_sec']), ('user', 2, 95.0))
        self.assertEqual(report['counts'], {'questions': 2, 'followups': 0, 'interruptions': 0})
        empty = [row for row in report['item_table'] if row['question_count'] == 0]
        self.assertTrue(empty and all(row[ind] is None for row in empty for ind in INDICATORS))   # shown as "—"
        state = rounds.get_round(rid, self.owner)['state']
        self.assertTrue(all(t['judgment_status'] == 'done' for t in state['turns'] if t['answer']))  # waited

    def test_early_end_during_interruption_counts_the_partial_answer(self):
        started = self.start()
        rid, first = started['round_id'], started['turn']
        hit = self.a.post(f'/api/rounds/{rid}/interrupt-check',
                          json={'turn_id': first['turn_id'], 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 12}).json()
        self.assertTrue(hit['interrupt'])
        # Ended while the interruption question is on screen (unanswered).
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'}).status_code, 200)
        report = self.a.get(f'/api/rounds/{rid}/report').json()
        self.assertEqual(report['answered_count'], 1)
        thread = report['questions'][0]['thread']
        self.assertEqual([e['kind'] for e in thread], ['QUESTION', 'ANSWER'])   # unanswered interruption dropped
        self.assertEqual(thread[1]['text'], LONG_PARTIAL)
        self.assertEqual(report['questions'][0]['interruption_count'], 0)

    def test_early_end_during_pending_return(self):
        started = self.start()
        rid, first = started['round_id'], started['turn']
        hit = self.a.post(f'/api/rounds/{rid}/interrupt-check',
                          json={'turn_id': first['turn_id'], 'partial_transcript': LONG_PARTIAL, 'elapsed_sec': 12}).json()
        self.assertTrue(self.answer(rid, hit['turn']['turn_id'], '용량은 확인 후 말씀드리겠습니다.')['pending_return'])
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'}).status_code, 200)
        report = self.a.get(f'/api/rounds/{rid}/report').json()
        self.assertEqual(report['questions'][0]['interruption_count'], 1)
        self.assertEqual(report['counts'], {'questions': 1, 'followups': 0, 'interruptions': 1})
        self.assertIsNone(self.a.get(f'/api/rounds/{rid}').json()['pending_return'])

    def test_end_without_any_answer_is_409_and_keeps_the_round(self):
        started = self.start()
        rid = started['round_id']
        response = self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('답변한 질문이 없어', response.json()['error'])
        state = self.a.get(f'/api/rounds/{rid}').json()
        self.assertEqual(state['status'], 'IN_PROGRESS')
        self.assertEqual(self.a.get(f'/api/rounds/{rid}/report').status_code, 409)
        self.answer(rid, started['turn']['turn_id'])                   # still usable afterwards
        self.assertEqual(self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'}).status_code, 200)

    def test_store_is_cleaned_up_on_round_delete(self):
        super().test_store_is_cleaned_up_on_round_delete()
        store = question_store.open_question_store()
        self.assertEqual(store._r.keys(REDIS_ENV['PTSSAM_REDIS_PREFIX'] + ':*'), [])

    def test_keys_expire_and_pop_is_atomic(self):
        started = self.start()
        rid = started['round_id']
        store = question_store.open_question_store()
        ttl = store._r.ttl(store._k(rid, 'queue'))
        self.assertTrue(0 < ttl <= question_store.DEFAULT_TTL_SEC)
        popped = []
        threads = [threading.Thread(target=lambda: popped.append(store.pop_next(rid))) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        ids = [item['id'] for item in popped if item]
        self.assertEqual(len(ids), len(set(ids)))              # never the same question twice
        self.assertEqual(sorted(ids), ['q2', 'q3', 'q4', 'q5', 'q6'])

    test_unreachable_redis_fails_round_start_with_503 = None


if __name__ == '__main__':
    unittest.main()
