"""/internal/ws/sessions(session_audio) + 실제 TurnLogic 결합 (가짜 LLM·TTS, 음성 엔진 없음, 네트워크 없음).

#58 test_ws_sessions를 옮겨 왔다. 답변은 answer.text(개발용)로 보낸다."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.ai_eval import be_contract, be_registry, rounds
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
            self.assertEqual([m['type'] for m in first], ['session.ready', 'question.ask'])   # ready before first ask
            self.assertEqual([m['seq'] for m in first], [1, 2])
            ready, ask = first[0]['data'], first[1]['data']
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
