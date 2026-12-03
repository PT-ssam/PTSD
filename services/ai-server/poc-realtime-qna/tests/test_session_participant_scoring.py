import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai_eval import be_registry, evaluation_jobs, lab_store, round_reports, rounds  # noqa: E402
from src.ai_eval.interfaces import SessionContext  # noqa: E402
from src.ai_eval.session_turns import SessionError, TurnLogic  # noqa: E402


def _make_analysis():
    judges = [
        {'key': 'J1', 'name': '기술 위원', 'base_role': 'TECH', 'focus': '아키텍처', 'item_keys': ['I1']},
        {'key': 'J2', 'name': '비용 위원', 'base_role': 'COST', 'focus': '예산', 'item_keys': ['I2']},
        {'key': 'J3', 'name': '운영 위원', 'base_role': 'OPS', 'focus': '운영', 'item_keys': ['I3']},
        {'key': 'J4', 'name': '보안 위원', 'base_role': 'SECURITY', 'focus': '보안', 'item_keys': ['I4']},
        {'key': 'J5', 'name': '사업 위원', 'base_role': 'DOMAIN', 'focus': '사업', 'item_keys': ['I5']},
    ]
    items = [{'key': f'I{i}', 'name': f'항목{i}', 'points': 20, 'judge_key': f'J{i}'} for i in range(1, 6)]
    questions = [
        {
            'id': f'q{i}',
            'criterion_key': f'항목{i}/질문{i}',
            'question_text': f'기본 질문 {i}입니다.',
            'asker': f'J{i}',
            'expert_roles': [f'J{i}'],
            'item_key': f'I{i}',
            'priority': 3,
            'evidence_refs': [{'file_id': 'f1', 'quote': f'근거 {i}', 'locator': f'p.{i}', 'section': '본문'}],
        }
        for i in range(1, 6)
    ]
    return {'judges': judges, 'evaluation_items': items, 'questions': questions, 'pipeline': 'legacy'}


class FakeGateway:
    def __init__(self, score_by_key: dict[str, int] | None = None):
        self.score_by_key = score_by_key or {}
        self.scored_keys: list[str] = []

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload):
        if schema_name == 'ptssam_round_judge_scores':
            jkey = system_prompt.rsplit('당신은 ', 1)[1].split(' ', 1)[0]
            self.scored_keys.append(jkey)
            val = self.score_by_key.get(jkey, 7)
            return SimpleNamespace(data={'scores': {
                'accuracy': {'score': val, 'applicable': True, 'reason': f'{jkey} accuracy'},
                'logic': {'score': val, 'reason': f'{jkey} logic'},
                'persuasion': {'score': val, 'reason': f'{jkey} persuasion'},
                'attitude': {'score': val, 'reason': f'{jkey} attitude'},
            }})
        raise AssertionError(f'unexpected schema {schema_name}')


class DummyTransport:
    async def send_question(self, question, audio_ref):
        pass

    async def send_event(self, type_, data):
        pass


class SessionParticipantScoringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, 'lab.sqlite3')
        self.env_patch = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.db_path})
        self.env_patch.start()
        lab_store._init_done.clear() if hasattr(lab_store, '_init_done') else None
        self.project_id = 'poc-proj-283'
        lab_store.seed_project(self.project_id, title='테스트 프로젝트', owner_id='owner-1', status='READY',
                               analysis=_make_analysis())
        be_registry.link_project('100', self.project_id, {})
        # 기본 위원 27~31 (J1~J5) + 같은 분야 추가 위원 33(J1), 34(J2), 35(J3), 36(J5)
        for pid, jkey, fcode in [
            ('27', 'J1', 'TECH'),
            ('28', 'J2', 'COST'),
            ('29', 'J3', 'OPS'),
            ('30', 'J4', 'SECURITY'),
            ('31', 'J5', 'DOMAIN'),
            ('33', 'J1', 'TECH'),
            ('34', 'J2', 'COST'),
            ('35', 'J3', 'OPS'),
            ('36', 'J5', 'DOMAIN'),
        ]:
            be_registry.link_persona(pid, self.project_id, jkey, fcode)

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def _run_session_and_report(self, *, session_id: str, mode: str, participants: list[str],
                                be_questions: list[dict], score_by_key: dict[str, int] | None = None):
        logic = TurnLogic(DummyTransport(), owner='owner-1')
        ctx = SessionContext(
            session_id=session_id,
            project_id='100',
            mode=mode,
            participant_persona_ids=list(participants),
        )
        with patch('src.ai_eval.session_turns.be_session_questions', return_value=(self.project_id, participants, be_questions)), \
             patch('src.ai_eval.rounds.prefetch_audio'), \
             patch('src.ai_eval.rounds._prefetch_queue'), \
             patch('src.ai_eval.rounds._schedule_next_select'), \
             patch('src.ai_eval.be_jobs.persona_profiles', return_value={}), \
             patch('src.ai_eval.be_jobs.persona_affinities', return_value={}):
            started, sat, _total = logic._start(ctx)
        round_id = started['round_id']
        # 첫 질문에 답변을 1건 기록해 보고서 채점 대상 스레드를 만든다
        first_turn_id = started['turn']['turn_id']
        with patch('src.ai_eval.rounds.prefetch_audio'), \
             patch('src.ai_eval.rounds._prefetch_queue'), \
             patch('src.ai_eval.rounds._schedule_next_select'), \
             patch('src.ai_eval.rounds._run_jobs'):
            rounds.answer_turn(round_id, 'owner-1', turn_id=first_turn_id, transcript='충분히 구체적인 답변입니다.', duration_sec=5.0)
        ctx_report = round_reports.prepare_report(round_id, 'owner-1', settle=False)
        gw = FakeGateway(score_by_key=score_by_key)
        thread = ctx_report['threads'][0]
        scored = round_reports._score_thread(gw, thread, ctx_report['judges'], ctx_report['items'],
                                             ctx_report['evidence'][thread['root']['id']], claim_checks=[])
        raw_report = {
            'scale': 10,
            'duration_sec': 30,
            'questions': [{
                'question_id': thread['root']['id'],
                'no': 1,
                'judge_key': thread['root']['asker'],
                'item_key': thread['root'].get('item_key'),
                'scores': scored['scores'],
                'avg': scored['avg'],
                'feedback': '피드백',
                'model_answer': '모범답안',
                'evidence': [],
                'claim_checks': [],
            }],
            'indicators': {ind: {'avg': scored['avg'][ind]} for ind in round_reports.INDICATORS},
            'item_table': [],
        }
        v1 = evaluation_jobs.to_report_v1(session_id, mode, ctx_report['state'], raw_report, self.project_id)
        return ctx_report, gw, v1

    def test_1_single_participant_practice(self):
        be_qs = [{'questionId': '1001', 'personaId': '28', 'text': '비용 위원 28 질문', 'priority': 5, 'metadata': {}}]
        ctx_r, gw, v1 = self._run_session_and_report(
            session_id='s-1', mode='PRACTICE', participants=['28'], be_questions=be_qs, score_by_key={'J2': 8}
        )
        self.assertEqual([j['persona_id'] for j in ctx_r['judges']], [28])
        self.assertEqual(gw.scored_keys, ['J2'])
        q = v1['questions'][0]
        self.assertEqual(q['askedByPersonaId'], 28)
        self.assertEqual(q['scores']['LOGIC']['byPersona'], {'28': 8})
        self.assertEqual(q['scores']['LOGIC']['reasons'], {'28': 'J2 logic'})
        self.assertEqual(q['scores']['LOGIC']['excludedPersonaIds'], [])
        self.assertEqual(q['scores']['LOGIC']['protectedPersonaIds'], [])
        self.assertEqual(q['scores']['LOGIC']['value'], 8)

    def test_2_second_persona_in_same_field_does_not_remap_to_first(self):
        # J1 분야에 27(미선택)과 33(선택)이 공존할 때 33만 선택 → 27이 절대 나오면 안 된다
        be_qs = [{'questionId': '1002', 'personaId': '33', 'text': '두 번째 기술 위원 33 질문', 'priority': 5, 'metadata': {}}]
        ctx_r, gw, v1 = self._run_session_and_report(
            session_id='s-2', mode='PRACTICE', participants=['33'], be_questions=be_qs, score_by_key={'J1': 9}
        )
        self.assertEqual([j['persona_id'] for j in ctx_r['judges']], [33])
        self.assertEqual(gw.scored_keys, ['J1'])
        q = v1['questions'][0]
        self.assertEqual(q['askedByPersonaId'], 33)
        self.assertEqual(q['scores']['LOGIC']['byPersona'], {'33': 9})
        self.assertNotIn('27', q['scores']['LOGIC']['byPersona'])
        self.assertEqual(q['scores']['LOGIC']['reasons'], {'33': 'J1 logic'})

    def test_3_seven_participants_including_duplicate_fields_and_excluding_27_30(self):
        # 8회차 재현: 28, 29, 31, 33, 34, 35, 36 선택 (27, 30 미선택)
        participants = ['28', '29', '31', '33', '34', '35', '36']
        be_qs = [
            {'questionId': '2001', 'personaId': '33', 'text': '기술 위원 33의 핵심 질문', 'priority': 5, 'metadata': {}},
            {'questionId': '2002', 'personaId': '34', 'text': '비용 위원 34의 질문', 'priority': 3, 'metadata': {}},
        ]
        # 7명 점수: 2, 4, 6, 8, 8, 10, 10 → 단순평균 = 48/7 = 6.857 → 반올림 7
        score_map = {'J2': 2, 'J3': 4, 'J5': 6, 'J1': 8, 'J2#34': 8, 'J3#35': 10, 'J5#36': 10}
        ctx_r, gw, v1 = self._run_session_and_report(
            session_id='s-7', mode='PRACTICE', participants=participants, be_questions=be_qs, score_by_key=score_map
        )
        self.assertEqual([j['persona_id'] for j in ctx_r['judges']], [28, 29, 31, 33, 34, 35, 36])
        self.assertEqual(len(gw.scored_keys), 7)
        q = v1['questions'][0]
        self.assertEqual(q['askedByPersonaId'], ctx_r['threads'][0]['root']['be_persona_id'])
        self.assertIn(q['askedByPersonaId'], (33, 34))
        self.assertNotIn(q['askedByPersonaId'], (27, 30))
        self.assertEqual(set(q['scores']['LOGIC']['byPersona'].keys()), set(participants))
        self.assertNotIn('27', q['scores']['LOGIC']['byPersona'])
        self.assertNotIn('30', q['scores']['LOGIC']['byPersona'])
        self.assertEqual(set(q['scores']['LOGIC']['reasons'].keys()), set(participants))
        self.assertEqual(q['scores']['LOGIC']['excludedPersonaIds'], [])
        self.assertEqual(q['scores']['LOGIC']['protectedPersonaIds'], [])
        self.assertEqual(q['scores']['LOGIC']['value'], 7)

    def test_4_real_mode_five_participants_plain_mean(self):
        participants = ['27', '28', '29', '30', '31']
        be_qs = [{'questionId': '3001', 'personaId': '27', 'text': '실전 위원 27 질문', 'priority': 5, 'metadata': {}}]
        # 5명 점수: 2, 4, 6, 8, 10 → 단순평균 30/5 = 6 (제외 없음)
        score_map = {'J1': 2, 'J2': 4, 'J3': 6, 'J4': 8, 'J5': 10}
        ctx_r, gw, v1 = self._run_session_and_report(
            session_id='s-real', mode='REAL', participants=participants, be_questions=be_qs, score_by_key=score_map
        )
        self.assertEqual([j['persona_id'] for j in ctx_r['judges']], [27, 28, 29, 30, 31])
        self.assertEqual(set(gw.scored_keys), {'J1', 'J2', 'J3', 'J4', 'J5'})
        q = v1['questions'][0]
        self.assertEqual(q['askedByPersonaId'], 27)
        self.assertEqual(q['scores']['LOGIC']['byPersona'], {'27': 2, '28': 4, '29': 6, '30': 8, '31': 10})
        self.assertEqual(q['scores']['LOGIC']['excludedPersonaIds'], [])
        self.assertEqual(q['scores']['LOGIC']['protectedPersonaIds'], [])
        self.assertEqual(q['scores']['LOGIC']['value'], 6)
        self.assertEqual(v1['scale']['aggregation'], 'PLAIN_MEAN')

    def test_5_missing_participant_in_seven_rejects_session_start(self):
        # 7명 중 1명(999) 미등록 → 세션 시작 거부 및 라운드 미생성
        logic = TurnLogic(DummyTransport(), owner='owner-1')
        ctx = SessionContext(
            session_id='s-miss-7',
            project_id='100',
            mode='PRACTICE',
            participant_persona_ids=['28', '29', '31', '33', '34', '35', '999'],
        )
        with patch('src.ai_eval.session_turns.be_session_questions', return_value=(self.project_id, [], [])), \
             patch('src.ai_eval.be_jobs.persona_profiles', return_value={}):
            with self.assertRaises(SessionError) as cm:
                logic._start(ctx)
        self.assertEqual(cm.exception.code, 'CONTEXT_LOAD_FAILED')
        self.assertEqual(rounds.list_rounds(self.project_id, 'owner-1'), [])

    def test_6_missing_single_participant_rejects_session_start(self):
        # 1명 선택 후 그 1명 미등록 → 기본 위원 경로로 폴백하지 않고 세션 시작 거부
        logic = TurnLogic(DummyTransport(), owner='owner-1')
        ctx = SessionContext(
            session_id='s-miss-1',
            project_id='100',
            mode='PRACTICE',
            participant_persona_ids=['999'],
        )
        with patch('src.ai_eval.session_turns.be_session_questions', return_value=(self.project_id, [], [])), \
             patch('src.ai_eval.be_jobs.persona_profiles', return_value={}):
            with self.assertRaises(SessionError) as cm:
                logic._start(ctx)
        self.assertEqual(cm.exception.code, 'CONTEXT_LOAD_FAILED')
        self.assertEqual(rounds.list_rounds(self.project_id, 'owner-1'), [])

    def test_7_scoring_failure_of_one_in_seven_fails_and_does_not_save_report(self):
        # 7명 중 1명(J5#36) 채점 호출 실패 → 평균 확정·저장 없이 RuntimeError 발생
        participants = ['28', '29', '31', '33', '34', '35', '36']
        be_qs = [{'questionId': '4001', 'personaId': '33', 'text': '기술 위원 33 질문', 'priority': 5, 'metadata': {}}]
        logic = TurnLogic(DummyTransport(), owner='owner-1')
        ctx = SessionContext(session_id='s-fail-7', project_id='100', mode='PRACTICE', participant_persona_ids=participants)
        with patch('src.ai_eval.session_turns.be_session_questions', return_value=(self.project_id, participants, be_qs)), \
             patch('src.ai_eval.rounds.prefetch_audio'), \
             patch('src.ai_eval.rounds._prefetch_queue'), \
             patch('src.ai_eval.rounds._schedule_next_select'), \
             patch('src.ai_eval.be_jobs.persona_profiles', return_value={}), \
             patch('src.ai_eval.be_jobs.persona_affinities', return_value={}):
            started, _, _ = logic._start(ctx)
        round_id = started['round_id']
        with patch('src.ai_eval.rounds.prefetch_audio'), \
             patch('src.ai_eval.rounds._prefetch_queue'), \
             patch('src.ai_eval.rounds._schedule_next_select'), \
             patch('src.ai_eval.rounds._run_jobs'):
            rounds.answer_turn(round_id, 'owner-1', turn_id=started['turn']['turn_id'], transcript='답변입니다.', duration_sec=5.0)
        ctx_report = round_reports.prepare_report(round_id, 'owner-1', settle=False)

        class FailingOneGateway(FakeGateway):
            def generate_json(self, *, task, schema_name, schema, system_prompt, payload):
                if schema_name == 'ptssam_round_judge_scores':
                    jkey = system_prompt.rsplit('당신은 ', 1)[1].split(' ', 1)[0]
                    if jkey == 'J5#36':
                        raise RuntimeError('LLM timeout')
                return super().generate_json(task=task, schema_name=schema_name, schema=schema,
                                             system_prompt=system_prompt, payload=payload)

        thread = ctx_report['threads'][0]
        with self.assertRaises(RuntimeError):
            round_reports._score_thread(FailingOneGateway(), thread, ctx_report['judges'], ctx_report['items'],
                                        ctx_report['evidence'][thread['root']['id']], claim_checks=[])
        self.assertIsNone(rounds.get_report(round_id))


if __name__ == '__main__':
    unittest.main()
