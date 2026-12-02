"""12/01 STT 두 갈래: ① 실시간 전사 → 판단(luna) / ② 턴 음성 저장 + Deepgram REST → 보고서(terra).

네트워크 없이 돈다: Deepgram REST 는 deepgram_stt.transcribe_bytes_detailed 를 가짜로, 턴 음성은 로컬 저장소(PTSSAM_TURN_AUDIO_STORE=local).
"""
from __future__ import annotations

import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import deepgram_stt, rounds, term_dictionary, turn_audio
from src.ai_eval import session_audio as SA
from tests import test_rounds as T
from tests import test_session_audio as TSA

WAV = deepgram_stt.wav_bytes(b'\x01\x00' * 16000)   # 1초


class VoiceRoundBase(unittest.TestCase):
    """test_rounds.RoundApiTest 의 준비 코드만 빌려 쓴다(상속하면 그 테스트들이 다시 돈다)."""
    setUp = T.RoundApiTest.setUp
    tearDown = T.RoundApiTest.tearDown
    settle = T.RoundApiTest.settle
    fake_tts = T.RoundApiTest.fake_tts
    make_project = T.RoundApiTest.make_project
    start = T.RoundApiTest.start

    def voice_env(self, **extra):
        env = {'DEEPGRAM_API_KEY': 'test-key', 'PTSSAM_TURN_AUDIO_STORE': 'local', **extra}
        return mock.patch.dict(os.environ, env)

    def report_answer(self, rid):
        self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
        report = self.a.get(f'/api/rounds/{rid}/report').json()
        return next(e for e in report['questions'][0]['thread'] if e['kind'] == 'ANSWER')


class VoiceRoundTest(VoiceRoundBase):
    def test_judgment_uses_live_and_report_uses_final(self):
        term_dictionary.save_auto_terms(self.project_id, [
            {'term': 'SER-004', 'kind': 'id', 'freq': 3, 'score': 9.0},
            {'term': '152량', 'kind': 'number', 'freq': 3, 'score': 3.0}], ['레이크하우스'])
        seen = {}

        def final(audio, keyterms=(), **_):
            seen['keyterms'] = list(keyterms)
            time.sleep(0.2)
            return {'text': '최종 전사: SER-004 는 온프레미스로 처리합니다.', 'model_versions': ['2026-08-04.771'],
                    'request_id': 'r1', 'stt_ms': 200, 'keyterms': len(keyterms)}
        with self.voice_env(), mock.patch.object(deepgram_stt, 'transcribe_bytes_detailed', final):
            started = self.start()
            rid, tid = started['round_id'], started['turn']['turn_id']
            began = time.perf_counter()
            rounds.answer_turn(rid, self.owner, turn_id=tid, transcript='라이브 전사', duration_sec=3.0,
                               audio=('turn.wav', 'audio/wav', WAV), live_stt={'source': 'stream', 'keyterms': 1})
            self.assertLess(time.perf_counter() - began, 0.2, '음성 저장 · 최종 전사는 답변 경로를 막지 않는다')
            answer = self.report_answer(rid)
        self.assertEqual(answer['text'], '최종 전사: SER-004 는 온프레미스로 처리합니다.')
        judged = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_answer_judgment']
        self.assertEqual(judged[0]['answer_transcript'], '라이브 전사')        # 판단은 실시간 전사만
        part = rounds.get_round(rid, self.owner)['state']['turns'][0]['answer']['parts'][0]
        self.assertEqual((part['judge_on'], part['live_transcript'], part['final_stt']), ('live', '라이브 전사', 'done'))
        self.assertEqual(part['final_transcript'], answer['text'])
        self.assertEqual(part['stt']['live']['source'], 'stream')
        self.assertEqual((part['stt']['final']['engine'], part['stt']['final']['model_versions']),
                         ('deepgram-rest', ['2026-08-04.771']))
        self.assertNotIn('stt_corrections', part)                                # 후처리 OFF(실험 11번)
        self.assertEqual(seen['keyterms'], ['SER-004'])                          # 문서 용어, 숫자 용어 제외
        self.assertEqual((part['audio']['store'], part['audio']['status']), ('local', 'stored'))
        stored = rounds.audio_root() / rid / 'turn-audio' / Path(part['audio']['key']).name
        self.assertEqual(stored.read_bytes(), WAV)

    def test_final_failure_keeps_live_transcript_for_report(self):
        def broken(*args, **kwargs):
            raise deepgram_stt.DeepgramError('Deepgram HTTP 503')
        with self.voice_env(), mock.patch.object(deepgram_stt, 'transcribe_bytes_detailed', broken):
            started = self.start()
            rid, tid = started['round_id'], started['turn']['turn_id']
            rounds.answer_turn(rid, self.owner, turn_id=tid, transcript='라이브 전사만 남는다', duration_sec=2.0,
                               audio=('turn.wav', 'audio/wav', WAV), live_stt={'source': 'stream'})
            answer = self.report_answer(rid)
        self.assertEqual(answer['text'], '라이브 전사만 남는다')
        part = rounds.get_round(rid, self.owner)['state']['turns'][0]['answer']['parts'][0]
        self.assertEqual((part['final_stt'], part['audio']['status']), ('failed', 'stored'))

    def test_judge_input_does_not_change_when_final_arrives_first(self):
        gate = threading.Event()
        original = rounds._judge_job_body

        def held(*args, **kwargs):                            # 판단 작업이 전사를 읽기 전에 붙잡아 두고
            gate.wait(10)                                     # 최종 전사가 먼저 끝나게 한다
            return original(*args, **kwargs)

        def final(audio, keyterms=(), **_):
            return {'text': '최종본', 'model_versions': [], 'request_id': None, 'stt_ms': 1, 'keyterms': 0}
        with self.voice_env(), mock.patch.object(deepgram_stt, 'transcribe_bytes_detailed', final), \
                mock.patch.object(rounds, '_judge_job_body', held):
            started = self.start()
            rid, tid = started['round_id'], started['turn']['turn_id']
            rounds.answer_turn(rid, self.owner, turn_id=tid, transcript='실시간본', duration_sec=1.0,
                               audio=('turn.wav', 'audio/wav', WAV), live_stt={'source': 'stream'})
            self.assertTrue(rounds.wait_background(rid, kinds=('stt',), timeout=10))
            self.assertEqual(rounds.get_round(rid, self.owner)['state']['turns'][0]['answer']['transcript'], '최종본')
            gate.set()
            self.settle()
        judged = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_answer_judgment']
        self.assertEqual(judged[0]['answer_transcript'], '실시간본')

    def test_interrupted_partial_gets_audio_and_final_transcript(self):
        def final(audio, keyterms=(), **_):
            return {'text': '끊기기 직전까지 한 말 전체', 'model_versions': [], 'request_id': None, 'stt_ms': 1,
                    'keyterms': 0}
        with self.voice_env(), mock.patch.object(deepgram_stt, 'transcribe_bytes_detailed', final):
            started = self.start()
            rid, tid = started['round_id'], started['turn']['turn_id']

            def partial(state):                           # interrupt_check 가 남기는 것과 같은 partial
                turn = rounds._turn(state, tid)
                rounds._record_answer(state, turn, '끊기기 전', 9.0, None)
                turn['answer']['partial'] = True
            rounds.update_state(rid, self.owner, partial)
            self.assertTrue(rounds.attach_part_audio(rid, self.owner, turn_id=tid, audio=WAV,
                                                     live_stt={'source': 'interrupted-partial'}))
            self.assertFalse(rounds.attach_part_audio(rid, self.owner, turn_id=tid, audio=WAV))   # 한 번만
            self.assertTrue(rounds.wait_background(rid, kinds=('stt',), timeout=10))
        answer = rounds.get_round(rid, self.owner)['state']['turns'][0]['answer']
        part = answer['parts'][0]
        self.assertEqual((part['live_transcript'], part['final_transcript'], answer['transcript']),
                         ('끊기기 전', '끊기기 직전까지 한 말 전체', '끊기기 직전까지 한 말 전체'))
        self.assertEqual(rounds.judge_text(answer), '끊기기 전')

    def test_report_retranscribes_from_stored_audio_when_job_was_lost(self):
        calls = []

        def final(audio, keyterms=(), **_):
            calls.append(audio)
            return {'text': '다시 전사', 'model_versions': [], 'request_id': None, 'stt_ms': 1, 'keyterms': 0}
        with self.voice_env(), mock.patch.object(deepgram_stt, 'transcribe_bytes_detailed', final):
            started = self.start()
            rid, tid = started['round_id'], started['turn']['turn_id']
            with mock.patch.object(rounds, 'voice_final_stt', lambda: 'deepgram'), \
                 mock.patch.object(rounds, '_background', lambda *a, **k: None):        # 작업이 사라진 상황
                rounds.answer_turn(rid, self.owner, turn_id=tid, transcript='라이브', duration_sec=1.0,
                                   audio=('turn.wav', 'audio/wav', WAV), live_stt={'source': 'stream'})
            part = rounds.get_round(rid, self.owner)['state']['turns'][0]['answer']['parts'][0]
            turn_audio.save(part['audio'], WAV)
            rounds.update_state(rid, self.owner, lambda s: rounds._turn(s, tid)['answer']['parts'][0]['audio']
                                .update(status='stored'))
            rounds.ensure_final_transcripts(rid, self.owner, timeout=5)
        part = rounds.get_round(rid, self.owner)['state']['turns'][0]['answer']['parts'][0]
        self.assertEqual((part['final_stt'], part['final_transcript'], calls), ('done', '다시 전사', [WAV]))

    def test_delete_round_removes_turn_audio(self):
        def final(audio, keyterms=(), **_):
            return {'text': 'x', 'model_versions': [], 'request_id': None, 'stt_ms': 1, 'keyterms': 0}
        with self.voice_env(), mock.patch.object(deepgram_stt, 'transcribe_bytes_detailed', final):
            started = self.start()
            rid, tid = started['round_id'], started['turn']['turn_id']
            rounds.answer_turn(rid, self.owner, turn_id=tid, transcript='라이브', duration_sec=1.0,
                               audio=('turn.wav', 'audio/wav', WAV), live_stt={'source': 'stream'})
            self.settle()
            self.assertTrue((rounds.audio_root() / rid / 'turn-audio').is_dir())
            rounds.delete_round(rid, self.owner)
        self.assertFalse((rounds.audio_root() / rid).exists())


class DeepgramFinalKeytermTest(unittest.TestCase):
    def test_final_keyterms_default_is_document_terms_only(self):
        with mock.patch.dict(os.environ, {'PTSSAM_STT_KEYTERMS': '', 'PTSSAM_DEEPGRAM_FINAL_EXTRA_KEYTERMS': ''}):
            self.assertEqual(deepgram_stt.final_keyterms(['UAT', '152량']), ['UAT'])

    def test_extra_terms_only_for_final(self):
        env = {'PTSSAM_STT_KEYTERMS': '', 'PTSSAM_DEEPGRAM_FINAL_EXTRA_KEYTERMS': '데이터, 콘텐츠, uat'}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(deepgram_stt.final_keyterms(['UAT']), ['UAT', '데이터', '콘텐츠'])
            self.assertEqual(deepgram_stt.select_keyterms(['UAT']), ['UAT'])   # 스트리밍에는 안 들어간다

    def test_model_versions(self):
        meta = {'model_info': {'a': {'name': 'general-nova-3', 'version': '2026-08-04.771'}}}
        self.assertEqual(deepgram_stt.model_versions(meta), ['2026-08-04.771'])
        self.assertEqual(deepgram_stt.model_versions(None), [])


# ---------------------------------------------------------------- 오디오 계층 → 턴 로직 전달

class VoiceTurns(TSA.FakeTurns):
    """새 TurnHandler: 턴 음성 · 실시간 전사 정보를 받고, 끊긴 턴 음성도 받는다."""
    stt_keyterms = ['UAT', 'SER-004']

    def __init__(self, transport, **kwargs):
        super().__init__(transport, **kwargs)
        self.voice, self.voice_audio, self.interrupted_audio, self.interrupted_bytes = [], [], [], []

    async def on_turn_end(self, turn_id, transcript, reason, speech_end_ms, *, audio=None, stt=None):
        self.voice.append((turn_id, len(audio or b''), stt))
        self.voice_audio.append(audio or b'')
        await super().on_turn_end(turn_id, transcript, reason, speech_end_ms)

    async def on_turn_interrupted(self, turn_id, *, audio, stt=None):
        self.interrupted_audio.append((turn_id, len(audio), stt['source']))
        self.interrupted_bytes.append(audio)


class InterruptingVoiceTurns(VoiceTurns, TSA.InterruptingTurns):
    pass


class KeytermEngines(TSA.Engines):
    """스트리밍 팩토리가 keyterms 를 받는 엔진(deepgram_stt.open_stream 과 같은 모양)."""

    def build(self):
        engines = super().build()
        inner = engines.stream_factory
        self.keyterms_seen = []

        def stream_factory(on_partial, keyterms=None):
            self.keyterms_seen.append(keyterms)
            return inner(on_partial)
        engines.stream_factory = stream_factory if inner else None
        return engines


class AudioHandOverTest(TSA.SessionAudioTest):
    """test_session_audio.SessionAudioTest 의 준비 코드 · 도우미를 그대로 쓰되 그 테스트는 다시 돌리지 않는다."""

    def voice_client(self, engines, handler):
        self.engines = engines
        app = FastAPI()
        app.include_router(SA.create_router(handler_factory=handler, engines_factory=engines.build))
        return TestClient(app)

    def test_turn_audio_and_live_stt_reach_new_handler(self):
        engines = KeytermEngines(stream='ok')
        with self.voice_client(engines, lambda t: VoiceTurns(t, n=1)) as client, self.connect(client) as ws:
            self.start(ws)
            self.answer(ws)
            self.recv_turn_end(ws)
            self.assertEqual(ws.receive_json()['type'], 'session.ended')
        turns = TSA.FakeTurns.instances[-1]
        self.assertEqual(turns.turns[0][1], '스트림 전사')
        turn_id, size, stt = turns.voice[0]
        # ② 음성 = 듣는 동안 받은 프레임 전부(말 15 + 무음 12 중 턴이 끝나기 전에 도착한 것). VAD 판단 버퍼(25)보다 짧지 않다.
        self.assertEqual(turn_id, 't1')
        self.assertTrue(25 * 640 <= size <= 27 * 640 and size % 640 == 0, size)
        self.assertEqual((stt['source'], stt['keyterms']), ('stream', 2))
        self.assertEqual(engines.keyterms_seen, [['UAT', 'SER-004']])        # 제안 용어 keyterm → 스트림

    def test_interrupted_turn_audio_is_handed_over(self):
        os.environ['PTSSAM_INTERRUPT_CHECK_SEC'] = '0.1'
        self.addCleanup(os.environ.pop, 'PTSSAM_INTERRUPT_CHECK_SEC', None)
        engines = TSA.Engines()
        with self.voice_client(engines, lambda t: InterruptingVoiceTurns(t, n=2)) as client, \
                self.connect(client) as ws:
            self.start(ws)
            for _ in range(15):                    # VAD 가 못 잡은 작은 소리(가짜 VAD 에서는 무음)
                ws.send_bytes(TSA.SILENCE)
            for _ in range(20):
                ws.send_bytes(TSA.SPEECH)
                time.sleep(0.02)
            end = self.recv_turn_end(ws)
            self.assertEqual(end['reason'], 'INTERRUPTED')
            self.recv_question(ws)
            # 세션을 정상 종료해 백그라운드 태스크(끊긴 턴 음성 전달)가 끝난 뒤 닫는다(바로 닫으면 테스트 클라이언트가
            # 남은 태스크를 취소하면서 가끔 CancelledError 가 난다 — 기존 끼어들기 테스트도 같은 이유로 흔들린다).
            ws.send_text('{"v": 1, "type": "session.end", "data": {}}')
            self.assertEqual(ws.receive_json()['type'], 'session.ended')
            with self.assertRaises(TSA.WebSocketDisconnect):
                ws.receive_json()
        turns = TSA.FakeTurns.instances[-1]
        self.assertEqual(len(turns.interrupted_audio), 1)
        turn_id, size, source = turns.interrupted_audio[0]
        self.assertEqual((turn_id, source), ('t1', 'interrupted-partial'))
        # 끊긴 턴도 ② 음성은 듣기 시작부터 전부다(VAD 버퍼라면 앞 무음은 pre-roll 10프레임뿐이고 11번째부터 말이다).
        audio = turns.interrupted_bytes[0]
        self.assertEqual(audio[:15 * 640], TSA.SILENCE * 15)
        self.assertEqual(audio[15 * 640:16 * 640], TSA.SPEECH)
        self.assertEqual(turns.voice, [])                                    # on_turn_end 는 부르지 않는다

    def _frames(self, audio: bytes) -> list[bytes]:
        return [audio[i:i + 640] for i in range(0, len(audio), 640)]

    def test_report_audio_keeps_sound_before_vad_detects_speech(self):
        """VAD 가 말 시작을 늦게 잡아도(앞 0.6초) ② 음성은 듣기 시작부터 전부 담는다. 실시간 스트림이 받은 것과 같다."""
        engines = TSA.Engines(stream='ok')
        with self.voice_client(engines, lambda t: VoiceTurns(t, n=1)) as client, self.connect(client) as ws:
            self.start(ws)
            for _ in range(30):
                ws.send_bytes(TSA.SILENCE)
            self.answer(ws)
            self.recv_turn_end(ws)
            self.assertEqual(ws.receive_json()['type'], 'session.ended')
        turns = TSA.FakeTurns.instances[-1]
        frames = self._frames(turns.voice_audio[0])
        self.assertEqual(frames[:30], [TSA.SILENCE] * 30)                   # VAD 버퍼라면 앞 무음은 10프레임(pre-roll)뿐
        self.assertEqual(frames.count(TSA.SPEECH), 15)
        self.assertEqual(len(frames), engines.streams[0].frames)            # 스트림(①)이 받은 프레임 수와 같다

    def test_report_audio_keeps_short_sound_vad_dropped_as_noise(self):
        """짧은 소리(0.1초)를 VAD 가 잡음으로 지우고 다시 기다려도 ② 음성에는 남는다."""
        engines = TSA.Engines(stream='ok')
        with self.voice_client(engines, lambda t: VoiceTurns(t, n=1)) as client, self.connect(client) as ws:
            self.start(ws)
            self.answer(ws, speech_frames=5, silence_frames=12)            # 100 ms < PTSSAM_VAD_MIN_SPEECH_MS(240)
            self.answer(ws)
            self.recv_turn_end(ws)
            self.assertEqual(ws.receive_json()['type'], 'session.ended')
        turns = TSA.FakeTurns.instances[-1]
        frames = self._frames(turns.voice_audio[0])
        self.assertEqual(frames.count(TSA.SPEECH), 20)                      # VAD 버퍼라면 15
        self.assertEqual(frames[:5], [TSA.SPEECH] * 5)

    def test_report_audio_buffer_drops_oldest_frames_over_cap(self):
        session = SA.AudioSession(None, None, handler_factory=lambda t: None, engines=TSA.Engines().build())
        session._answer_audio_cap = 3 * 640
        for frame in (b'\x01' * 640, b'\x02' * 640, b'\x03' * 640, b'\x04' * 640):
            session._keep_answer_audio('t1', frame)
        self.assertEqual(session._take_answer_audio('t1'), b'\x02' * 640 + b'\x03' * 640 + b'\x04' * 640)
        self.assertEqual(session._take_answer_audio('t1'), b'')                # 꺼내면 비운다
        session._keep_answer_audio('t1', b'\x05' * 640)
        self.assertEqual(session._take_answer_audio('t2'), b'')                 # 다른 턴 것은 주지 않는다


# 상속한 SessionAudioTest 의 테스트는 여기서 다시 돌리지 않는다.
for _name in [n for n in dir(TSA.SessionAudioTest) if n.startswith('test_')]:
    if _name not in AudioHandOverTest.__dict__:
        setattr(AudioHandOverTest, _name, None)


if __name__ == '__main__':
    unittest.main()
