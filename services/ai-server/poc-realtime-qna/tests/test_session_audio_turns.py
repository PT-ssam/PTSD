"""/internal/ws/sessions(session_audio) + 실제 TurnLogic 결합 (가짜 LLM·TTS, 음성 엔진 없음, 네트워크 없음).

#58 test_ws_sessions를 옮겨 왔다. 답변은 answer.text(개발용)로 보낸다."""
from __future__ import annotations

import os
import unittest
from threading import Event
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.ai_eval import be_contract, be_registry, rounds, session_turns
from src.ai_eval import session_audio as SA
from tests import test_agent_pipeline as A
from tests import test_rounds as T
from tests.test_session_turns import PERSONAS

SCHEMA = {'question.ask': 'questionAskEvent', 'turn.end': 'turnEndEvent', 'judgment.update': 'judgmentUpdateEvent',
          'followup.added': 'followupAddedEvent', 'session.ended': 'sessionEndedEvent'}


def text_engines():
    return SA.AudioEngines(vad_factory=lambda: (lambda frame: False), transcribe=lambda pcm: '',
                           turn_probability=lambda pcm: 1.0, synthesize=None)


class SessionAudioTurnLogicTest(unittest.TestCase):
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
        token = patch.dict(os.environ, {'DOCUMENT_JOB_DISPATCH_TOKEN': 'ws-token'})
        token.start()
        self.patches.append(token)
        self.project_id = self.make_project(A.agent_analysis())
        be_registry.link_project('42', self.project_id)
        for key, pid in PERSONAS.items():
            be_registry.link_persona(pid, self.project_id, key, be_contract.ROLE_FIELD[be_contract.JUDGE_ROLE[key]], 'ash')
        app = FastAPI()
        app.include_router(SA.create_router(engines_factory=text_engines))
        self.ws_client = TestClient(app)

    def start_message(self):
        return {'v': 1, 'type': 'session.start',
                'data': {'sessionId': '501', 'projectId': '42', 'mode': 'PRACTICE', 'roundNo': 1, 'personaSetId': '7',
                         'participantPersonaIds': [str(p) for p in PERSONAS.values()]}}

    def assert_contract(self, message):
        schema = SCHEMA.get(message['type'])
        if schema:
            self.assertEqual(be_contract.validate(schema, message), [], message)

    def receive_until(self, ws, wanted):
        seen = []
        while True:
            message = ws.receive_json()
            self.assert_contract(message)
            seen.append(message)
            if message['type'] == wanted:
                return seen

    def test_auth_rejected_without_or_with_wrong_bearer(self):
        for headers in ({}, {'Authorization': 'Bearer nope'}):
            with self.subTest(headers=headers), self.assertRaises(WebSocketDisconnect):
                with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
                    ws.receive_text()

    def test_text_session_ready_question_answer_and_user_end(self):
        headers = {'Authorization': 'Bearer ws-token'}
        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            ws.send_json(self.start_message())
            first = self.receive_until(ws, 'question.ask')
            self.assertEqual([m['type'] for m in first], ['session.ready', 'session.checkpoint', 'question.ask'])
            self.assertEqual([m['seq'] for m in first], [1, 2, 3])
            ready, ask = first[0]['data'], first[-1]['data']
            self.assertEqual(ready['sessionId'], '501')
            self.assertEqual(len(ready['personas']), 5)
            self.assertIsNone(ask['audio'])
            ws.send_json({'v': 1, 'type': 'answer.text', 'data': {'turnId': ask['turnId'], 'transcript': '근거 자료로 확인하겠습니다.'}})
            nxt = self.receive_until(ws, 'question.ask')
            self.assertNotEqual(nxt[-1]['data']['turnId'], ask['turnId'])
            ws.send_json({'v': 1, 'type': 'session.end', 'data': {}})
            ended = self.receive_until(ws, 'session.ended')[-1]
            self.assertEqual(ended['data']['reason'], 'USER')
            self.assertEqual(be_registry.session_for('501')['project_id'], self.project_id)

    def test_transport_loss_resumes_same_round_and_turn(self):
        headers = {'Authorization': 'Bearer ws-token'}
        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            ws.send_json(self.start_message())
            frames = self.receive_until(ws, 'question.ask')
            checkpoint = frames[-2]['data']
            turn_id = frames[-1]['data']['turnId']
        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            request = self.start_message()
            request['type'] = 'session.resume'
            request['data']['checkpoint'] = checkpoint
            ws.send_json(request)
            frames = self.receive_until(ws, 'question.ask')
            self.assertEqual(frames[0]['type'], 'session.resumed')
            self.assertEqual(frames[-2]['data']['snapshot']['roundId'], checkpoint['snapshot']['roundId'])
            self.assertEqual(frames[-1]['data']['turnId'], turn_id)

    def disconnect_after_save(self, *, ending):
        headers = {'Authorization': 'Bearer ws-token'}
        dropped = Event()
        target = 'session.ended' if ending else 'session.checkpoint'
        original_send = SA.AudioSession.send_json

        async def drop_after_save(session, kind, data):
            if kind == target:
                dropped.set()
            elif not dropped.is_set():
                await original_send(session, kind, data)

        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            ws.send_json(self.start_message())
            checkpoint = self.receive_until(ws, 'question.ask')[-2]['data']
            answer = {'v': 1, 'type': 'answer.text', 'data': {
                'turnId': checkpoint['snapshot']['currentTurnId'], 'transcript': '첫 번째 답변입니다.'}}
            if ending:
                ws.send_json(answer)
                checkpoint = self.receive_until(ws, 'question.ask')[-2]['data']
            with patch.object(SA.AudioSession, 'send_json', drop_after_save):
                ws.send_json({'v': 1, 'type': 'session.end', 'data': {}} if ending else answer)
                self.assertTrue(dropped.wait(15))
        request = self.start_message()
        request['type'] = 'session.resume'
        request['data']['checkpoint'] = checkpoint
        return request

    def test_stale_checkpoint_restores_committed_turn_and_accepts_answer(self):
        request = self.disconnect_after_save(ending=False)
        snapshot = request['data']['checkpoint']['snapshot']
        state = rounds.get_round(snapshot['roundId'], None)['state']
        current = state['current_turn_id']
        self.assertNotEqual(current, snapshot['currentTurnId'])
        with self.ws_client.websocket_connect(SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'}) as ws:
            ws.send_json(request)
            frames = self.receive_until(ws, 'question.ask')
            self.assertEqual(frames[-1]['data']['turnId'], current)
            self.assertEqual(frames[-2]['data']['snapshot']['mainAsked'],
                             len([t for t in state['turns'] if t['kind'] == 'QUESTION']))
            ws.send_json({'v': 1, 'type': 'answer.text', 'data': {'turnId': current, 'transcript': '두 번째 답변입니다.'}})
            frames = self.receive_until(ws, 'question.ask')
            self.assertNotEqual(frames[-1]['data']['turnId'], current)
            self.assertEqual(rounds.answered_count(rounds.get_round(snapshot['roundId'], None)['state']), 2)

    def test_lost_terminal_frame_replays_committed_result(self):
        request = self.disconnect_after_save(ending=True)
        for _ in range(2):
            with self.ws_client.websocket_connect(SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'}) as ws:
                ws.send_json(request)
                result = ws.receive_json()
                self.assertEqual(result['type'], 'session.recoveredEnd')
                self.assertEqual((result['data']['reason'], result['data']['completedTurns']), ('USER', 1))

    def test_retry_after_resume_handled_without_backend_confirmation(self):
        request = self.disconnect_after_save(ending=False)
        checkpoint = request['data']['checkpoint']
        headers = {'Authorization': 'Bearer ws-token'}
        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            ws.send_json(request)
            self.assertEqual(ws.receive_json()['type'], 'session.resumed')
        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            ws.send_json(request)
            frames = self.receive_until(ws, 'question.ask')
            self.assertEqual(frames[0]['type'], 'session.resumed')
            self.assertEqual(frames[-2]['data']['snapshot']['roundId'], checkpoint['snapshot']['roundId'])
            self.assertEqual(frames[-1]['data']['turnId'], rounds.get_round(checkpoint['snapshot']['roundId'], None)['state']['current_turn_id'])

    def test_finished_round_requires_same_session_and_round_binding(self):
        request = self.disconnect_after_save(ending=True)
        snapshot = request['data']['checkpoint']['snapshot']
        for session_id, round_id in [('other-session', snapshot['roundId']), ('501', 'other-round')]:
            with self.subTest(session_id=session_id, round_id=round_id):
                if session_id == '501':
                    be_registry.link_session(session_id, round_id, snapshot['projectId'], 'PRACTICE')
                request['data']['sessionId'] = session_id
                with self.ws_client.websocket_connect(SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'}) as ws:
                    ws.send_json(request)
                    result = ws.receive_json()
                    self.assertEqual(result['type'], 'error')
                    self.assertEqual(result['data']['code'], 'RESUME_FAILED')

    def test_committed_final_answer_recovers_exhaustion_once(self):
        A.UpdateGateway.update_status = 'complete'
        headers = {'Authorization': 'Bearer ws-token'}
        stopped = Event()

        async def stop_before_end(handler, reason):
            self.assertEqual(reason, 'QUESTIONS_EXHAUSTED')
            stopped.set()

        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            ws.send_json(self.start_message())
            frames = self.receive_until(ws, 'question.ask')
            checkpoint = frames[-2]['data']
            rid = checkpoint['snapshot']['roundId']
            # 이 라운드의 다른 질문을 이미 충족한 항목으로 만든다. 실제 마지막 답변과 판정은 WS로 처리한다.
            with rounds.round_lock(rid):
                row = rounds.get_round(rid, self.owner)
                state = row['state']
                current = rounds._turn(state, state['current_turn_id'])
                store = rounds._sync_store(state)
                for q in state['questions']:
                    if q['id'] != current['question_id']:
                        store.set_status(rid, q['id'], 'complete')
                        state['question_status'][q['id']] = 'complete'
                rounds._write_state(rid, self.owner, state)
            with patch.object(session_turns.TurnLogic, '_finish', stop_before_end):
                ws.send_json({'v': 1, 'type': 'answer.text', 'data': {
                    'turnId': current['id'], 'transcript': '마지막 질문에 답변했습니다.'}})
                self.assertTrue(stopped.wait(15))
        state = rounds.get_round(rid, self.owner)['state']
        self.assertEqual((state['status'], state['current_turn_id'], rounds.answered_count(state)),
                         ('IN_PROGRESS', None, 1))
        request = self.start_message()
        request.update(type='session.resume')
        request['data']['checkpoint'] = checkpoint
        with patch.object(rounds, 'end_round', wraps=rounds.end_round) as end:
            for _ in range(2):
                with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
                    ws.send_json(request)
                    frame = ws.receive_json()
                    self.assertEqual(frame['type'], 'session.recoveredEnd')
                    self.assertEqual((frame['data']['reason'], frame['data']['completedTurns']),
                                     ('QUESTIONS_EXHAUSTED', 1))
            end.assert_called_once()
        self.assertEqual(rounds.get_round(rid, self.owner)['state']['end_reason'], 'completed')

    def test_saved_answer_with_remaining_question_resumes_without_ending(self):
        request = self.disconnect_after_save(ending=False)
        rid = request['data']['checkpoint']['snapshot']['roundId']
        with rounds.round_lock(rid):
            state = rounds.get_round(rid, self.owner)['state']
            next_turn = state['turns'].pop()
            state['current_turn_id'] = None
            store = rounds._sync_store(state)
            store.set_status(rid, next_turn['question_id'], 'pending')
            rounds._write_state(rid, self.owner, state)
        with self.ws_client.websocket_connect(SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'}) as ws:
            ws.send_json(request)
            frames = self.receive_until(ws, 'question.ask')
            self.assertEqual(frames[0]['type'], 'session.resumed')
            state = rounds.get_round(rid, self.owner)['state']
            self.assertEqual((state['status'], state['current_turn_id']), ('IN_PROGRESS', frames[-1]['data']['turnId']))
            self.assertEqual(rounds.answered_count(state), 1)

    def test_ambiguous_between_turn_states_do_not_end(self):
        request = self.disconnect_after_save(ending=False)
        rid = request['data']['checkpoint']['snapshot']['roundId']
        for boundary in ('missing-legacy-field', 'unanswered', 'pending-return'):
            with self.subTest(boundary=boundary):
                state = rounds.get_round(rid, self.owner)['state']
                state['current_turn_id'] = None
                if boundary == 'missing-legacy-field':
                    del state['current_turn_id']
                if boundary == 'pending-return':
                    state['pending_return'] = {'turn_id': 't1'}
                rounds._write_state(rid, self.owner, state)
                with self.ws_client.websocket_connect(SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'}) as ws:
                    ws.send_json(request)
                    self.assertEqual(ws.receive_json()['data']['code'], 'RESUME_FAILED')
                self.assertEqual(rounds.get_round(rid, self.owner)['state']['status'], 'IN_PROGRESS')

    def test_active_resume_never_registers_a_missing_or_mismatched_binding(self):
        request = self.disconnect_after_save(ending=False)
        snapshot = request['data']['checkpoint']['snapshot']
        for sid in ('legacy-unmapped', 'wrong-round'):
            with self.subTest(session=sid):
                if sid == 'wrong-round':
                    be_registry.link_session(sid, 'another-round', snapshot['projectId'], 'PRACTICE')
                before = be_registry.session_for(sid)
                request['data']['sessionId'] = sid
                with self.ws_client.websocket_connect(SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'}) as ws:
                    ws.send_json(request)
                    self.assertEqual(ws.receive_json()['data']['code'], 'RESUME_FAILED')
                self.assertEqual(be_registry.session_for(sid), before)

    def test_errors_before_start_and_bad_context(self):
        headers = {'Authorization': 'Bearer ws-token'}
        with self.ws_client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
            ws.send_json({'v': 1, 'type': 'answer.text', 'data': {'turnId': 't', 'transcript': 'x'}})
            error = ws.receive_json()
            self.assertEqual((error['type'], error['data']['code'], error['data']['fatal']), ('error', 'INVALID_EVENT', False))
            bad = self.start_message()
            bad['data'].update(projectId='nope', participantPersonaIds=[])
            with patch('src.ai_eval.be_jobs.get_from_be', lambda path: (404, None)):
                ws.send_json(bad)
                error = ws.receive_json()
            self.assertEqual((error['data']['code'], error['data']['fatal']), ('CONTEXT_LOAD_FAILED', True))


if __name__ == '__main__':
    unittest.main()
