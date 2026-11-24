"""J-03 WS 오디오 계층 테스트. 음성 엔진(VAD · STT · Smart Turn · TTS)과 턴 로직을 가짜로 바꿔 모델 없이 돈다.

턴 로직 결합(박준형 TurnLogic)은 수요일 11:30에 실제로 붙여 본다. 여기서는 SessionTransport · WS 경로 · 턴 종료 규칙만 본다.
"""
import json
import os
import time
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import be_contract as C
from src.ai_eval import session_audio as SA
from src.ai_eval.interfaces import OutgoingQuestion

SPEECH = b'\x10\x00' * 320          # 640 B, 가짜 VAD에서 "말"
SILENCE = bytes(640)                # 640 B, "무음"
TTS_BYTES = 9600                    # 200 ms @ 24 kHz → 바이너리 2조각


def question(no, kind='MAIN'):
    return OutgoingQuestion(turn_id=f't{no}', question_ref=f'00000000-0000-4000-8000-00000000000{no}',
                            persona_id='7', kind=kind, question_no=no, text=f'{no}번 질문입니다. 근거를 말씀해 주세요.')


class FakeTurns:
    """TurnHandler 가짜: 질문 n개를 묻고 끝나면 session.ended."""
    instances = []

    def __init__(self, transport, n=3, fail_start=False):
        self.transport, self.n, self.fail_start = transport, n, fail_start
        self.turns, self.ended_with = [], None
        FakeTurns.instances.append(self)

    async def on_session_start(self, ctx):
        if self.fail_start:
            raise RuntimeError('CONTEXT_LOAD_FAILED')
        self.ctx = ctx
        await self.transport.send_question(question(1), None)
        return {'personas': [{'personaId': '7', 'voice': 'cedar'}]}

    async def on_turn_end(self, turn_id, transcript, reason, speech_end_ms):
        self.turns.append((turn_id, transcript, reason, speech_end_ms))
        if len(self.turns) < self.n:
            await self.transport.send_question(question(len(self.turns) + 1), None)
        else:
            await self.transport.send_event('session.ended', {'reason': 'QUESTIONS_EXHAUSTED',
                                                              'completedTurns': len(self.turns),
                                                              'mainAsked': self.n, 'followupsAsked': 0})

    async def on_answer_finish(self, turn_id):
        return None

    async def on_session_end(self, reason='USER'):
        self.ended_with = reason


class Engines:
    def __init__(self, probabilities=None, tts=True, tts_fail=False):
        self.probabilities = list(probabilities or [])
        self.voices, self.stt_inputs = [], []
        self.tts, self.tts_fail = tts, tts_fail

    def build(self):
        def synthesize(text, voice):
            self.voices.append(voice)
            if self.tts_fail:
                raise RuntimeError('tts down')
            return bytes(TTS_BYTES)

        def transcribe(pcm):
            self.stt_inputs.append(len(pcm))
            return f'답변 {len(self.stt_inputs)}'

        def probability(pcm):
            time.sleep(0.05)                    # 판단 중에도 프레임이 계속 들어오는 상황을 일부러 만든다
            return self.probabilities.pop(0) if self.probabilities else 0.9

        return SA.AudioEngines(vad_factory=lambda: (lambda frame: any(frame)), transcribe=transcribe,
                               turn_probability=probability, synthesize=synthesize if self.tts else None)


def start_message(**data):
    return json.dumps({'v': 1, 'type': 'session.start', 'seq': 0, 'ts': '2026-11-25T02:30:00Z',
                       'data': {'sessionId': '1', **data}})


class SessionAudioTest(unittest.TestCase):
    env = {'PTSSAM_VAD_SILENCE_MS': '200', 'PTSSAM_MAX_ANSWER_SEC': '120', 'PTSSAM_NO_SPEECH_SEC': '30',
           'PTSSAM_WS_TOKEN': ''}

    def setUp(self):
        FakeTurns.instances = []
        self.patch = mock.patch.dict(os.environ, self.env)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def client(self, engines=None, **turn_kwargs):
        self.engines = engines or Engines()
        app = FastAPI()
        app.include_router(SA.create_router(handler_factory=lambda t: FakeTurns(t, **turn_kwargs),
                                            engines_factory=self.engines.build))
        return TestClient(app)

    def recv_question(self, ws, chunks=2):
        msg = ws.receive_json()
        self.assertEqual(msg['type'], 'question.ask')
        self.assertEqual(C.validate('questionAskEvent', msg), [])
        audio = [ws.receive_bytes() for _ in range(chunks)]
        return msg, audio

    def answer(self, ws, speech_frames=15, silence_frames=12):
        for _ in range(speech_frames):
            ws.send_bytes(SPEECH)
        for _ in range(silence_frames):
            ws.send_bytes(SILENCE)

    def recv_turn_end(self, ws):
        msg = ws.receive_json()
        self.assertEqual(msg['type'], 'turn.end')
        self.assertEqual(C.validate('turnEndEvent', msg), [])
        return msg['data']

    def test_three_questions_flow(self):
        with self.client() as client, client.websocket_connect('/internal/ws/sessions') as ws:
            ws.send_text(start_message(projectId='42', mode='PRACTICE'))
            seqs = []
            for no in (1, 2, 3):
                ask, audio = self.recv_question(ws)
                seqs.append(ask['seq'])
                self.assertEqual(ask['data']['turnId'], f't{no}')
                self.assertEqual(ask['data']['audio']['durationMs'], 200)
                self.assertEqual([len(chunk) for chunk in audio], [4800, 4800])
                self.answer(ws)
                end = self.recv_turn_end(ws)
                self.assertEqual((end['turnId'], end['reason']), (f't{no}', 'VAD'))
                self.assertIsInstance(end['speechEndMs'], int)
            ended = ws.receive_json()
            self.assertEqual(ended['type'], 'session.ended')
            self.assertEqual(C.validate('sessionEndedEvent', ended), [])
        turns = FakeTurns.instances[0].turns
        self.assertEqual([(t[0], t[1], t[2]) for t in turns],
                         [('t1', '답변 1', 'VAD'), ('t2', '답변 2', 'VAD'), ('t3', '답변 3', 'VAD')])
        self.assertEqual(seqs, sorted(seqs))
        # 전사 버퍼 = 말 15프레임 + 판단까지의 무음 10프레임(200 ms), 말 앞 무음이 없으니 pre-roll 0
        self.assertEqual(self.engines.stt_inputs[0], 25 * 640)
        self.assertEqual(self.engines.voices[1:], ['cedar', 'cedar'])     # session.ready 정보로 위원 목소리 사용

    def test_smart_turn_continuing_waits_for_next_silence(self):
        engines = Engines(probabilities=[0.1, 0.9])
        with self.client(engines, n=1) as client, client.websocket_connect('/internal/ws/sessions') as ws:
            ws.send_text(start_message())
            self.recv_question(ws)
            self.answer(ws, silence_frames=12)          # 무음 → Smart Turn "아직" → 끝나지 않음
            time.sleep(0.2)
            self.answer(ws, speech_frames=5, silence_frames=12)
            end = self.recv_turn_end(ws)
            self.assertEqual(end['reason'], 'VAD')
            ws.receive_json()                           # session.ended
        self.assertEqual(engines.stt_inputs, [(15 + 12 + 5 + 10) * 640])

    def test_no_speech(self):
        with mock.patch.dict(os.environ, {'PTSSAM_NO_SPEECH_SEC': '0.3'}):
            with self.client(n=1) as client, client.websocket_connect('/internal/ws/sessions') as ws:
                ws.send_text(start_message())
                self.recv_question(ws)
                for _ in range(5):
                    ws.send_bytes(SILENCE)
                end = self.recv_turn_end(ws)
                self.assertEqual((end['reason'], end['speechEndMs']), ('NO_SPEECH', None))
                ws.receive_json()
        self.assertEqual(FakeTurns.instances[0].turns[0][1:3], ('', 'NO_SPEECH'))
        self.assertEqual(self.engines.stt_inputs, [])

    def test_max_answer(self):
        with mock.patch.dict(os.environ, {'PTSSAM_MAX_ANSWER_SEC': '0.2'}):
            with self.client(n=1) as client, client.websocket_connect('/internal/ws/sessions') as ws:
                ws.send_text(start_message())
                self.recv_question(ws)
                self.answer(ws, speech_frames=15, silence_frames=0)
                self.assertEqual(self.recv_turn_end(ws)['reason'], 'MAX_ANSWER')
                ws.receive_json()

    def test_invalid_frames_are_dropped(self):
        with self.client(n=1) as client, client.websocket_connect('/internal/ws/sessions') as ws:
            ws.send_text(start_message())
            self.recv_question(ws)
            ws.send_bytes(b'\x01' * 100)
            ws.send_text(json.dumps({'v': 1, 'type': 'answer.finish', 'data': {}}))   # 계약에 없음 → 무시
            self.answer(ws)
            self.assertEqual(self.recv_turn_end(ws)['reason'], 'VAD')
            ws.receive_json()

    def test_text_only_when_tts_fails(self):
        with self.client(Engines(tts_fail=True), n=1) as client, client.websocket_connect('/internal/ws/sessions') as ws:
            ws.send_text(start_message())
            ask = ws.receive_json()
            self.assertEqual((ask['type'], ask['data']['audio']), ('question.ask', None))
            self.answer(ws)
            self.assertEqual(self.recv_turn_end(ws)['reason'], 'VAD')
            ws.receive_json()

    def test_start_failure_ends_session_with_error(self):
        with self.client(fail_start=True) as client, client.websocket_connect('/internal/ws/sessions') as ws:
            ws.send_text(start_message())
            ended = ws.receive_json()
            self.assertEqual((ended['type'], ended['data']['reason']), ('session.ended', 'ERROR'))
            self.assertEqual(C.validate('sessionEndedEvent', ended), [])

    def test_disconnect_calls_on_session_end(self):
        with self.client() as client:
            with client.websocket_connect('/internal/ws/sessions') as ws:
                ws.send_text(start_message())
                self.recv_question(ws)
            time.sleep(0.2)
        self.assertEqual(FakeTurns.instances[0].ended_with, 'USER')

    def test_bearer_token_when_configured(self):
        with mock.patch.dict(os.environ, {'PTSSAM_WS_TOKEN': 'secret-token'}):
            with self.client() as client:
                with self.assertRaises(Exception):
                    with client.websocket_connect('/internal/ws/sessions') as ws:
                        ws.receive_json()
                with client.websocket_connect('/internal/ws/sessions',
                                              headers={'Authorization': 'Bearer secret-token'}) as ws:
                    ws.send_text(start_message())
                    self.recv_question(ws)

    def test_turn_metrics_logged(self):
        with self.assertLogs('ptssam.turn_metrics', level='INFO') as logs:
            with self.client(n=1) as client, client.websocket_connect('/internal/ws/sessions') as ws:
                ws.send_text(start_message())
                self.recv_question(ws)
                self.answer(ws)
                self.recv_turn_end(ws)
                ws.receive_json()
        record = json.loads(logs.records[0].getMessage())
        for key in ('turnId', 'reason', 'speech_end', 'smart_turn_ts', 'turn_end_sent_ts', 'ws_sent_ts',
                    'tts_first_byte_ms', 'stt_ms'):
            self.assertIn(key, record)


class CollectorTest(unittest.TestCase):
    def test_pre_roll_and_silence_check_once(self):
        collector = SA.TurnCollector(silence_ms=100, max_answer_ms=10_000)
        collector.start('t1')
        events = [collector.feed(SILENCE, False) for _ in range(15)]
        events += [collector.feed(SPEECH, True) for _ in range(3)]
        events += [collector.feed(SILENCE, False) for _ in range(12)]
        self.assertEqual(events.count('CHECK'), 1)
        self.assertEqual(len(collector.audio), (SA.PRE_ROLL_FRAMES + 3 + 12) * 640)


if __name__ == '__main__':
    unittest.main()
