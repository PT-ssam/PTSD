"""마이크 보정: 소음 → 발화 측정, 문턱 계산, 회차 중 말 판정(SpeechGate), WS 흐름."""
import math
import os
import unittest
from unittest import mock

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import mic_calibration as M
from src.ai_eval import session_audio as SA
from tests.test_session_audio import Engines, FakeTurns, start_message


def tone(hz: float, db: float, frames: int = 1, phase: int = 0) -> bytes:
    """hz 사인파, RMS 크기 db(dBFS)."""
    n = 320 * frames
    t = (np.arange(n) + phase) / M.RATE
    amp = 10 ** (db / 20) * math.sqrt(2) * 32768
    return (amp * np.sin(2 * math.pi * hz * t)).astype(np.int16).tobytes()


def noise(db: float, seed: int = 0) -> bytes:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(320)
    x = x / np.sqrt(np.mean(x * x)) * 10 ** (db / 20) * 32768
    return x.astype(np.int16).tobytes()


class MeasureTest(unittest.TestCase):
    def test_frame_db_and_pitch(self):
        self.assertAlmostEqual(M.frame_db(tone(200, -20)), -20, delta=0.5)
        self.assertEqual(M.frame_db(bytes(640)), M.SILENCE_DB)
        self.assertAlmostEqual(M.frame_pitch(tone(150, -20, frames=2)), 150, delta=5)
        self.assertAlmostEqual(M.frame_pitch(tone(240, -20, frames=2)), 240, delta=8)
        self.assertIsNone(M.frame_pitch(noise(-20) + noise(-20, seed=1)))

    def test_quiet_room_gate_sits_between_noise_and_speech(self):
        result = M.compute([-60.0] * 100, [-25.0] * 75, [150.0] * 20)
        self.assertEqual((result.quality, round(result.snr_db)), ('good', 35))
        self.assertAlmostEqual(result.gate_db, -60 + 0.35 * 35, places=3)
        self.assertFalse(result.check_pitch)          # 조용하면 피치까지 보지 않는다

    def test_noisy_room_keeps_gate_below_speech_and_checks_pitch(self):
        result = M.compute([-35.0] * 100, [-25.0] * 75, [180.0] * 20)
        self.assertEqual(result.quality, 'noisy')
        self.assertLessEqual(result.gate_db, -25 - M.MIN_GATE_MARGIN_DB)
        self.assertGreater(result.gate_db, -35)
        self.assertTrue(result.check_pitch)

    def test_no_speech_falls_back_to_noise_margin(self):
        result = M.compute([-50.0] * 100, [-49.0] * 10, [])
        self.assertEqual((result.quality, result.speech_db, result.gate_db), ('no_speech', None, -44.0))
        self.assertIn('주변 소음 기준', result.data()['message'])

    def test_quiet_voice(self):
        self.assertEqual(M.compute([-70.0] * 100, [-50.0] * 75, []).quality, 'quiet')


class CalibratorTest(unittest.TestCase):
    def test_stages_and_result(self):
        c = M.Calibrator()
        steps = [c.feed(noise(-55, seed=i), True) for i in range(100)]
        self.assertEqual(steps[-1], 'speech')
        self.assertEqual(steps.count('speech'), 1)
        step = None
        for i in range(200):
            step = c.feed(tone(160, -22, phase=320 * i), True)
            if step:
                break
        self.assertEqual(step, 'done')
        result = c.finish()
        self.assertEqual(result.quality, 'good')
        self.assertAlmostEqual(result.pitch_hz, 160, delta=6)
        self.assertGreaterEqual(result.speech_ms, M.SPEECH_TARGET_MS)

    def test_speech_stage_times_out_without_voice(self):
        c = M.Calibrator(ambient_ms=200, speech_timeout_ms=400)
        steps = [c.feed(noise(-55, seed=i), True) for i in range(30)]
        self.assertEqual([s for s in steps if s], ['speech', 'done'])
        self.assertEqual(c.finish().quality, 'no_speech')


class SpeechGateTest(unittest.TestCase):
    def test_background_sound_below_gate_is_not_speech(self):
        gate = M.SpeechGate(M.compute([-50.0] * 100, [-20.0] * 75, []))     # gate ≈ −39.5
        self.assertFalse(gate(noise(-45), True))       # VAD 는 말이라고 해도 작으면 아니다
        self.assertFalse(M.SpeechGate(gate.result)(tone(150, -22), False))   # VAD 가 아니라고 하면 아니다
        self.assertTrue(gate(tone(150, -22), True))

    def test_short_dips_are_bridged_then_released(self):
        gate = M.SpeechGate(M.compute([-50.0] * 100, [-20.0] * 75, []))
        self.assertTrue(gate(tone(150, -22), True))
        results = [gate(noise(-60, seed=i), False) for i in range(5)]
        self.assertEqual(results, [True] * M.SpeechGate.HANGOVER_FRAMES + [False, False])

    def test_noisy_room_requires_speaker_pitch_to_start(self):
        result = M.compute([-35.0] * 100, [-20.0] * 75, [150.0] * 20)      # SNR 15 미만이 되게
        result.speech_db = -24.0
        self.assertTrue(result.check_pitch)
        gate = M.SpeechGate(result)
        low = tone(80, -22, frames=2)                  # 범위(105~210 Hz) 밖 낮은 소리
        self.assertFalse(gate(low[:640], True))
        self.assertFalse(gate(low[640:], True))
        voice = tone(150, -22, frames=3)
        gate(voice[:640], True)
        self.assertTrue(gate(voice[640:1280], True))
        self.assertTrue(gate(tone(80, -22, frames=2)[640:], True))   # 말하는 도중에는 피치를 보지 않는다


class CalibrationSessionTest(unittest.TestCase):
    env = {'PTSSAM_VAD_SILENCE_MS': '200', 'PTSSAM_MAX_ANSWER_SEC': '120', 'PTSSAM_NO_SPEECH_SEC': '30',
           'DOCUMENT_JOB_DISPATCH_TOKEN': 'ws-token', 'PTSSAM_INTERNAL_TOKEN': '', 'PTSSAM_MIC_CALIBRATION': ''}

    def setUp(self):
        FakeTurns.instances = []
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engines = Engines()
        app = FastAPI()
        app.include_router(SA.create_router(handler_factory=lambda t: FakeTurns(t, n=1), engines_factory=self.engines.build))
        self.client = TestClient(app)

    def connect(self):
        return self.client.websocket_connect(SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'})

    def test_calibration_runs_before_ready_and_tunes_turn_detection(self):
        with self.connect() as ws:
            ws.send_text(start_message(calibration=True))
            prompt = ws.receive_json()
            self.assertEqual((prompt['type'], prompt['data']['stage']), ('calibration.prompt', 'ambient'))
            for i in range(100):
                ws.send_bytes(noise(-55, seed=i))
            prompt = ws.receive_json()
            self.assertEqual((prompt['type'], prompt['data']['stage']), ('calibration.prompt', 'speech'))
            for i in range(80):
                ws.send_bytes(tone(160, -22, phase=320 * i))
            result = ws.receive_json()
            self.assertEqual(result['type'], 'calibration.result')
            self.assertEqual((result['data']['quality'], result['data']['applied']), ('good', True))
            self.assertAlmostEqual(result['data']['pitchHz'], 160, delta=6)
            self.assertEqual(ws.receive_json()['type'], 'session.ready')
            self.assertEqual(ws.receive_json()['type'], 'question.ask')
            ws.receive_bytes()
            ws.receive_bytes()
            # 소음 수준의 소리(가짜 VAD 는 말이라고 함)는 말로 세지 않고, 목소리 + 무음이면 턴이 끝난다
            for i in range(20):
                ws.send_bytes(noise(-55, seed=200 + i))
            for i in range(15):
                ws.send_bytes(tone(160, -22, phase=320 * i))
            silence_frames = int(self.env['PTSSAM_VAD_SILENCE_MS']) // SA.FRAME_MS
            for _ in range(M.SpeechGate.HANGOVER_FRAMES + silence_frames):
                ws.send_bytes(bytes(640))
            end = ws.receive_json()
            self.assertEqual((end['type'], end['data']['reason']), ('turn.end', 'VAD'))
            self.assertEqual(ws.receive_json()['type'], 'session.ended')
            self.assertEqual(ws.receive()['type'], 'websocket.close')

    def test_skip_finishes_with_noise_only(self):
        with self.connect() as ws:
            ws.send_text(start_message(calibration=True))
            ws.receive_json()
            for i in range(100):
                ws.send_bytes(noise(-50, seed=i))
            self.assertEqual(ws.receive_json()['data']['stage'], 'speech')
            ws.send_text('{"v":1,"type":"calibration.skip","data":{}}')
            result = ws.receive_json()
            self.assertEqual((result['type'], result['data']['quality']), ('calibration.result', 'no_speech'))
            self.assertEqual(ws.receive_json()['type'], 'session.ready')

    def test_without_flag_session_starts_immediately(self):
        with self.connect() as ws:
            ws.send_text(start_message())
            self.assertEqual(ws.receive_json()['type'], 'session.ready')


if __name__ == '__main__':
    unittest.main()
