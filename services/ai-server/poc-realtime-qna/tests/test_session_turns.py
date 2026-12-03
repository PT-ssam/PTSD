"""P-06 WS 턴 로직 — session_turns.TurnLogic over the rounds engine with a fake SessionTransport (fakes only)."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from src.ai_eval import be_contract, be_registry, cushions, rounds
from src.ai_eval.interfaces import SessionContext, SessionTransport, TurnHandler
from src.ai_eval.session_turns import SessionError, TurnLogic
from tests import test_agent_pipeline as A
from tests import test_rounds as T

PERSONAS = {'J1': 315, 'J2': 312, 'J3': 313, 'J4': 314, 'J5': 311}


class FakeTransport:
    def __init__(self):
        self.log: list[tuple] = []

    async def send_question(self, question, audio_ref):
        self.log.append(('question', question.data(None)))

    async def send_event(self, type_, data):
        self.log.append(('event', type_, data))

    def questions(self):
        return [entry[1] for entry in self.log if entry[0] == 'question']

    def events(self, type_):
        return [entry[2] for entry in self.log if entry[0] == 'event' and entry[1] == type_]

    def index(self, pred):
        return next(i for i, entry in enumerate(self.log) if pred(entry))


class TurnLogicTest(unittest.IsolatedAsyncioTestCase):
    setUp_base = T.RoundApiTest.setUp
    tearDown = T.RoundApiTest.tearDown
    fake_tts = T.RoundApiTest.fake_tts
    settle = T.RoundApiTest.settle
    make_project = T.RoundApiTest.make_project

    def setUp(self):
        self.setUp_base()
        A.UpdateGateway.update_status = 'hold'
        extra = patch.object(rounds, 'configured_gateway', A.UpdateGateway)
        extra.start()
        self.patches.append(extra)
        self.project_id = self.make_project(A.agent_analysis())
        be_registry.link_project('42', self.project_id)
        for key, pid in PERSONAS.items():
            be_registry.link_persona(pid, self.project_id, key, be_contract.ROLE_FIELD[be_contract.JUDGE_ROLE[key]], 'ash')
        self.transport = FakeTransport()
        self.logic = TurnLogic(self.transport)
        self.ctx = SessionContext.from_message({
            'sessionId': '123', 'projectId': '42', 'mode': 'REAL', 'roundNo': 1, 'personaSetId': '7',
            'participantPersonaIds': [str(p) for p in PERSONAS.values()]})

    async def asyncTearDown(self):
        # 임시 DB를 지우기 전에 용어 사전 로딩과 판정 결과 전송을 마친다.
        await self.logic.drain()

    def assert_valid(self):
        for entry in self.transport.log:
            if entry[0] == 'question':
                schema, body = 'questionAskEvent', be_contract.envelope('question.ask', entry[1], 1)
            else:
                schema = {'judgment.update': 'judgmentUpdateEvent', 'followup.added': 'followupAddedEvent',
                          'session.ended': 'sessionEndedEvent'}.get(entry[1])
                if schema is None:
                    continue
                body = be_contract.envelope(entry[1], entry[2], 1)
            self.assertEqual(be_contract.validate(schema, body), [], (schema, body))

    def test_protocol(self):
        self.assertIsInstance(self.logic, TurnHandler)
        self.assertIsInstance(self.transport, SessionTransport)

    async def test_full_session_main_questions_followup_ordering(self):
        ready = await self.logic.on_session_start(self.ctx)
        self.assertEqual(ready['audioIn']['frameBytes'], 640)
        self.assertEqual({p['personaId'] for p in ready['personas']}, set(PERSONAS.values()))
        self.assertGreaterEqual(ready['totalMainQuestions'], 5)
        self.assertEqual(be_registry.session_for('123')['round_id'], self.logic.round_id)
        self.assertEqual(len(self.transport.questions()), 1)          # first question sent right away

        first = self.transport.questions()[0]
        await self.logic.on_turn_end(first['turnId'], '답변입니다. 온프레미스로 처리합니다.', 'VAD', 600)
        second = self.transport.questions()[1]
        await self.logic.drain()
        # next question went out before the (hold) judgment of the first turn
        q_idx = self.transport.index(lambda e: e[0] == 'question' and e[1]['turnId'] == second['turnId'])
        j_idx = self.transport.index(lambda e: e[0] == 'event' and e[1] == 'judgment.update'
                                     and e[2]['turnId'] == first['turnId'])
        self.assertLess(q_idx, j_idx)
        judged = self.transport.events('judgment.update')[0]
        self.assertEqual((judged['updateStatus'], judged['grade'], judged['resolution']), ('hold', 'YELLOW', 'UNVERIFIABLE'))
        self.assertEqual(judged['feedback']['weakLogic'], ['근거 없이 단정'])
        added = self.transport.events('followup.added')
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]['purposeType'], 'EVIDENCE_REQUEST')
        self.assertEqual(added[0]['parentQuestionRef'], first['questionRef'])

        A.UpdateGateway.update_status = 'complete'
        for _ in range(20):
            if self.logic.ended:
                break
            current = self.transport.questions()[-1]
            await self.logic.on_turn_end(current['turnId'], '충분한 답변입니다. 수치는 99.95%입니다.', 'VAD', 500)
        await self.logic.drain()
        self.assertTrue(self.logic.ended)
        kinds = [q['kind'] for q in self.transport.questions()]
        self.assertGreaterEqual(kinds.count('MAIN'), 5)
        self.assertEqual(kinds.count('FOLLOWUP'), 1)
        follow = next(q for q in self.transport.questions() if q['kind'] == 'FOLLOWUP')
        self.assertEqual((follow['purposeType'], follow['parentQuestionRef']), ('EVIDENCE_REQUEST', first['questionRef']))
        self.assertTrue(all(isinstance(q['personaId'], int) for q in self.transport.questions()))
        # every asked turn got exactly one judgment.update
        turn_ids = [q['turnId'] for q in self.transport.questions()]
        judged_ids = [e['turnId'] for e in self.transport.events('judgment.update')]
        self.assertEqual(sorted(judged_ids), sorted(turn_ids))
        self.assertEqual(self.transport.events('session.notice')[0]['code'], 'QUESTIONS_EXHAUSTED')
        ended = self.transport.events('session.ended')[0]
        self.assertEqual((ended['reason'], ended['followupsAsked']), ('QUESTIONS_EXHAUSTED', 1))
        self.assertEqual(self.transport.log[-1][1], 'session.ended')
        self.assertTrue(all(ms <= 300 for ms in self.logic.selection_ms), self.logic.selection_ms)
        self.assertIsNotNone(be_registry.session_for('123')['ended_at'])
        self.assert_valid()

    async def test_persona_affinity_from_settings_shapes_round(self):
        """심사위원 설정에서 고른 우호도(BE 페르소나 작업 본문의 affinity)가 회차 설정 attitude 로 들어간다
        → 질문 말머리 · 꼬리질문 수 · 질문 음성 감정에 쓰인다."""
        import json as _json
        from src.ai_eval import be_jobs
        body = {'jobId': 'j-aff', 'attemptNo': 1, 'projectId': '42', 'personaSetId': '7', 'files': [],
                'personas': [{'personaId': '312', 'affinity': 'CHALLENGING'}, {'personaId': '315', 'affinity': 'FRIENDLY'},
                             {'personaId': '313', 'affinity': 'NEUTRAL'}]}
        be_jobs.PERSONA_JOBS.put(be_jobs._persona_key('j-aff', 1), {
            'job_id': 'j-aff', 'attempt_no': 1, 'body_sha256': 'x', 'body_json': _json.dumps(body), 'status': 'SUCCEEDED',
            'seq': 1, 'created_at': '2026-11-27T00:00:00Z', 'updated_at': '2026-11-27T00:00:00Z'})
        self.assertEqual(be_jobs.persona_affinities(['312', '315', '999']), {'312': 'CHALLENGING', '315': 'FRIENDLY'})
        await self.logic.on_session_start(self.ctx)
        state = rounds.get_round(self.logic.round_id, None)['state']
        self.assertEqual(state['persona_settings']['J2'], {'attitude': 'hostile'})
        self.assertEqual(state['persona_settings']['J1'], {'attitude': 'friendly'})
        self.assertEqual(state['persona_settings']['J3'], {'attitude': 'neutral'})
        self.assertNotIn('J4', state['persona_settings'])

    async def test_interruption_gate_lead_in_and_move_on_to_next_main(self):
        """마스터 오케스트레이터 조건이 맞을 때만 LLM 끼어들기 판단 → INTERRUPTION 질문(첫마디 포함)
        → 끼어든 질문에 답하면 원 질문은 거기까지 판정하고 다음 본 질문으로 간다."""
        from types import SimpleNamespace

        calls = []

        def fake_call(question_text, asker, asker_judge, candidates, items, partial, elapsed_sec, evidence):
            calls.append(partial)
            return SimpleNamespace(data={'interrupt': True, 'judge_key': candidates[0]['key'],
                                         'question_text': '그 수치의 근거 문서가 어디에 있습니까?', 'reason': '근거 확인'})

        await self.logic.on_session_start(self.ctx)
        first = self.transport.questions()[0]
        with patch.object(rounds, '_interruption_call', fake_call), \
                patch.object(rounds, 'retrieve_evidence', lambda *a, **k: []):
            # 조건 미달(답변 3초): LLM을 부르지 않는다
            self.assertIsNone(await self.logic.maybe_interrupt(first['turnId'], '가' * 60, 3.0))
            self.assertEqual(calls, [])
            cut = await self.logic.maybe_interrupt(first['turnId'], '저희는 온프레미스 GPU 서버로 ' * 3, 12.0)
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(cut)
        self.assertEqual(cut.kind, 'INTERRUPTION')
        lead = cut.delivery['lead_in']                                         # 중립 위원 첫마디(cushions.py)
        self.assertIn(lead, [c.text for c in cushions.CUSHIONS if 'INTERRUPTION' in c.events and 'neutral' in c.attitudes])
        self.assertEqual(cut.text, f'{lead} 그 수치의 근거 문서가 어디에 있습니까?')
        self.assertEqual(cut.delivery['event'], 'INTERRUPTION')
        await self.logic.send_interruption(cut)
        self.assertEqual(self.transport.questions()[-1]['turnId'], cut.turn_id)
        await self.logic.on_turn_end(cut.turn_id, '근거 문서는 부록 3에 있습니다.', 'VAD', 500)
        nxt = self.transport.questions()[-1]
        self.assertEqual(nxt['kind'], 'MAIN')
        self.assertNotIn(nxt['turnId'], (first['turnId'], cut.turn_id))
        await self.logic.drain()
        self.assert_valid()

    async def test_interruption_checks_stop_after_limit_and_switch_off(self):
        await self.logic.on_session_start(self.ctx)
        first = self.transport.questions()[0]
        with patch.object(self.logic, 'check_interruption', side_effect=lambda *a: asyncio.sleep(0)) as check:
            for _ in range(5):
                await self.logic.maybe_interrupt(first['turnId'], '가' * 60, 30.0)
            self.assertEqual(check.call_count, 3)                              # PTSSAM_INTERRUPT_MAX_CHECKS 기본 3
            with patch.dict('os.environ', {'PTSSAM_INTERRUPTIONS': 'off'}):
                self.assertIsNone(await self.logic.maybe_interrupt('other', '가' * 60, 30.0))

    async def test_no_speech_is_red_without_llm(self):
        await self.logic.on_session_start(self.ctx)
        first = self.transport.questions()[0]
        before = T.FakeGateway.calls.count('ptssam_question_update')
        await self.logic.on_turn_end(first['turnId'], '들리지 않는 잡음', 'NO_SPEECH', None)
        await self.logic.drain()
        judged = next(e for e in self.transport.events('judgment.update') if e['turnId'] == first['turnId'])
        self.assertEqual((judged['updateStatus'], judged['grade'], judged['resolution']), ('incomplete', 'RED', 'UNRESOLVED'))
        self.assertEqual(T.FakeGateway.calls.count('ptssam_question_update'), before)
        self.assertEqual(self.transport.events('followup.added'), [])
        self.assert_valid()

    async def test_stale_turn_is_rejected_not_fatal(self):
        await self.logic.on_session_start(self.ctx)
        await self.logic.on_turn_end('t99', '답변', 'VAD', 1)
        error = self.transport.events('error')[0]
        self.assertEqual((error['code'], error['fatal']), ('INVALID_EVENT', False))
        self.assertEqual(len(self.transport.questions()), 1)

    async def test_user_end(self):
        await self.logic.on_session_start(self.ctx)
        first = self.transport.questions()[0]
        await self.logic.on_turn_end(first['turnId'], '답변입니다.', 'MANUAL', 100)
        await self.logic.on_session_end('USER')
        ended = self.transport.events('session.ended')[0]
        self.assertEqual((ended['reason'], ended['completedTurns']), ('USER', 1))
        self.assertEqual(rounds.get_round(self.logic.round_id, None)['state']['end_reason'], 'user')
        self.assert_valid()

    async def test_unknown_project_is_context_load_failed(self):
        ctx = SessionContext.from_message({'sessionId': '9', 'projectId': 'nope'})
        with self.assertRaises(SessionError) as caught:
            await TurnLogic(FakeTransport()).on_session_start(ctx)
        self.assertEqual(caught.exception.code, 'CONTEXT_LOAD_FAILED')

    async def test_plain_poc_project_without_registry(self):
        ctx = SessionContext.from_message({'sessionId': '10', 'projectId': self.project_id, 'mode': 'REAL'})
        ready = await self.logic.on_session_start(ctx)
        self.assertEqual(len(ready['personas']), 5)
        self.assertIn(self.transport.questions()[0]['personaId'], PERSONAS)   # judge key when unmapped
        self.assert_valid()

    async def test_be_session_start_with_session_id_only(self):
        """조직 BE(develop 44bcbb9): session.start = {sessionId}만 → GET /api/internal/sessions/{id}/questions."""
        import json as _json
        from src.ai_eval import be_jobs, lab_store
        analysis = _json.loads(lab_store.get_proposal(self.project_id, None)['analysis_json'])
        rows, links = [], []
        for key, pid in PERSONAS.items():
            for q in [q for q in analysis['questions'] if q.get('asker') == key][:2]:
                ref = be_contract.question_ref(q)
                links.append((ref, q['id'], str(pid)))
                rows.append({'questionId': str(len(rows) + 1), 'personaId': str(pid), 'text': q['question_text'],
                             'priority': 1, 'metadata': {'questionRef': ref}})
        be_registry.link_questions(self.project_id, links)
        calls = []

        def fake_get(path):
            calls.append(path)
            return 200, {'status': 200, 'message': '세션 질문을 조회했습니다.', 'data': rows}

        with patch.object(be_jobs, 'get_from_be', fake_get):
            ready = await self.logic.on_session_start(SessionContext.from_message({'sessionId': '555'}))
        self.assertEqual(calls, ['/internal/sessions/555/questions'])
        # 위원 목록 = BE가 돌려준 질문의 personaId(질문 없는 위원은 BE 응답에도 없다)
        self.assertEqual(sorted(p['personaId'] for p in ready['personas']), sorted({int(r['personaId']) for r in rows}))
        self.assertEqual(be_registry.session_for('555')['project_id'], self.project_id)
        self.assertEqual(len(self.transport.questions()), 1)
        self.assert_valid()

    async def test_be_start_context_unlinked_project_falls_back_to_lookup(self):
        """develop 7668b74: session.start에 BE projectId·mode·roundNo·참여 위원이 오지만 매핑이 없는 경우(파드 재시작 등)."""
        import json as _json
        from src.ai_eval import be_jobs, lab_store
        analysis = _json.loads(lab_store.get_proposal(self.project_id, None)['analysis_json'])
        rows, links = [], []
        for key, pid in PERSONAS.items():
            q = next((q for q in analysis['questions'] if q.get('asker') == key), None)
            if q is None:
                continue
            ref = be_contract.question_ref(q)
            links.append((ref, q['id'], str(pid)))
            rows.append({'questionId': str(len(rows) + 1), 'personaId': str(pid), 'text': q['question_text'],
                         'priority': 1, 'metadata': {'questionRef': ref}})
        be_registry.link_questions(self.project_id, links)
        seated = [r['personaId'] for r in rows][:3]
        message = {'sessionId': '777', 'projectId': '9042', 'mode': 'REAL', 'roundNo': 2,
                   'personaSetId': '31', 'participantPersonaIds': seated}
        with patch.object(be_jobs, 'get_from_be', lambda path: (200, {'data': rows})):
            ready = await self.logic.on_session_start(SessionContext.from_message(message))
        self.assertEqual(be_registry.session_for('777')['project_id'], self.project_id)
        self.assertEqual(ready['mode'], 'REAL')
        self.assertEqual(sorted(str(p['personaId']) for p in ready['personas']), sorted(seated))  # BE 명단 우선
        self.assert_valid()

    async def test_be_session_lookup_errors(self):
        from src.ai_eval import be_jobs
        for reply, code in (((404, None), 'CONTEXT_LOAD_FAILED'), ((200, {'data': []}), 'NO_QUESTIONS'),
                            ((200, {'data': [{'personaId': '1', 'text': 'q', 'priority': 1,
                                              'metadata': {'questionRef': 'unknown'}}]}), 'CONTEXT_LOAD_FAILED'),
                            ((503, None), 'CONTEXT_LOAD_FAILED')):
            with self.subTest(reply=reply), patch.object(be_jobs, 'get_from_be', lambda path, r=reply: r):
                with self.assertRaises(SessionError) as caught:
                    await TurnLogic(FakeTransport()).on_session_start(SessionContext.from_message({'sessionId': '9'}))
                self.assertEqual(caught.exception.code, code)


if __name__ == '__main__':
    unittest.main()
