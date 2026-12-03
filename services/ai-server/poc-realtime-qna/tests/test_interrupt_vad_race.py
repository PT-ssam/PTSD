import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ai_eval.interfaces import OutgoingQuestion  # noqa: E402
from ai_eval.session_audio import AudioEngines, AudioSession, AudioSettings  # noqa: E402
from ai_eval.session_turns import TurnLogic  # noqa: E402
from ai_eval import rounds  # noqa: E402


class InterruptVadRaceTest(unittest.IsolatedAsyncioTestCase):
    async def test_vad_ends_turn_during_interruption_pre_tts_delivers_question_and_preserves_audio(self):
        sent_events: list[tuple[str, dict]] = []
        sent_bytes: list[bytes] = []
        interrupted_audio: list[tuple[str, bytes | None]] = []
        send_interruption_calls: list[str] = []
        synth_started = asyncio.Event()
        release_synth = asyncio.Event()

        async def send_text(raw: str):
            msg = json.loads(raw)
            sent_events.append((msg['type'], msg['data']))

        async def send_bytes(data: bytes):
            sent_bytes.append(data)

        class FakeHandler:
            def __init__(self, transport):
                self.transport = transport
                self.on_turn_end_called = asyncio.Event()

            async def on_turn_end(self, turn_id, transcript, reason, speech_end_ms, *, audio=None, stt=None):
                # 끼어들기가 이미 DB에 커밋된 상황 → TurnLogic은 on_turn_interrupted로 음성을 넘기고 종료한다
                await self.on_turn_interrupted(turn_id, audio=audio, stt=stt)
                self.on_turn_end_called.set()

            async def on_turn_interrupted(self, turn_id, *, audio=None, stt=None):
                interrupted_audio.append((turn_id, audio))

            async def send_interruption(self, question: OutgoingQuestion):
                send_interruption_calls.append(question.turn_id)
                await self.transport.send_question(question, None)

        engines = AudioEngines(
            vad_factory=lambda: None,
            turn_probability=lambda audio: 1.0,
            synthesize=lambda text, voice=None: b'\x00\x01' * 160,
            transcribe=lambda audio, keyterms=None: '답변 텍스트',
        )
        session = AudioSession(
            send_text,
            send_bytes,
            handler_factory=FakeHandler,
            engines=engines,
            settings=AudioSettings(no_speech_sec=30.0),
        )
        session.handler = FakeHandler(session.transport)
        session._held = None
        session._listening = 't4'
        session._answer_audio_turn = 't4'
        session._answer_audio = bytearray(b'\x11\x22' * 320)

        async def slow_synth(question: OutgoingQuestion):
            synth_started.set()
            await release_synth.wait()
            return b'\x00\x01' * 160

        session._synthesize_pcm = slow_synth

        q_t5 = OutgoingQuestion(
            turn_id='t5',
            question_ref='q-t5',
            persona_id=10,
            kind='INTERRUPTION',
            question_no=1,
            text='잠깐만요, 그 부분 근거가 있나요?',
        )

        # 1) 끼어들기 Pre-TTS 시작
        interrupt_task = asyncio.create_task(session._interrupt('t4', q_t5))
        await synth_started.wait()

        # 2) Pre-TTS 진행 도중 사용자가 말을 멈춰 VAD _end_turn('t4') 발화
        session._end_turn('t4', 'VAD', audio=b'\x33\x44' * 160)
        await session.handler.on_turn_end_called.wait()

        # 3) Pre-TTS 완료
        release_synth.set()
        await interrupt_task

        types = [t for t, _ in sent_events]
        # turn.end(t4) 는 정확히 1회, question.ask(t5) 보다 반드시 먼저 전송
        self.assertEqual(types.count('turn.end'), 1)
        self.assertIn('question.ask', types)
        self.assertLess(types.index('turn.end'), types.index('question.ask'))
        self.assertNotIn('error', types)
        self.assertEqual(send_interruption_calls, ['t5'])
        self.assertEqual(len(interrupted_audio), 1)
        self.assertEqual(interrupted_audio[0][0], 't4')
        self.assertTrue(len(interrupted_audio[0][1] or b'') > 0)
        self.assertGreater(len(sent_bytes), 0)

    async def test_session_ended_during_pre_tts_does_not_deliver_interruption(self):
        sent_events: list[tuple[str, dict]] = []
        synth_started = asyncio.Event()
        release_synth = asyncio.Event()

        async def send_text(raw: str):
            msg = json.loads(raw)
            sent_events.append((msg['type'], msg['data']))

        async def send_bytes(data: bytes):
            pass

        class FakeHandler:
            def __init__(self, transport):
                self.transport = transport

            async def send_interruption(self, question: OutgoingQuestion):
                await self.transport.send_question(question, None)

        session = AudioSession(
            send_text,
            send_bytes,
            handler_factory=FakeHandler,
            engines=AudioEngines(
                vad_factory=lambda: None,
                turn_probability=lambda audio: 1.0,
                transcribe=lambda audio, keyterms=None: '',
            ),
        )
        session.handler = FakeHandler(session.transport)
        session._held = None
        session._listening = 't4'

        async def slow_synth(question: OutgoingQuestion):
            synth_started.set()
            await release_synth.wait()
            return b'\x00\x01' * 160

        session._synthesize_pcm = slow_synth
        q_t5 = OutgoingQuestion(
            turn_id='t5',
            question_ref='q-t5',
            persona_id=10,
            kind='INTERRUPTION',
            question_no=1,
            text='잠깐만요.',
        )

        interrupt_task = asyncio.create_task(session._interrupt('t4', q_t5))
        await synth_started.wait()
        await session._mark_ended()
        release_synth.set()
        await interrupt_task

        self.assertEqual(sent_events, [])

    async def test_turn_logic_attaches_audio_and_skips_invalid_event_when_interrupted(self):
        events: list[tuple[str, dict]] = []
        attached: list[tuple[str, bytes | None]] = []

        class FakeTransport:
            async def send_question(self, question, audio_ref):
                pass

            async def send_event(self, type_, data):
                events.append((type_, data))

        logic = TurnLogic(FakeTransport())
        logic.round_id = 'round-1'
        logic.current_turn_id = 't4'

        async def fake_on_turn_interrupted(turn_id, *, audio=None, stt=None):
            attached.append((turn_id, audio))

        logic.on_turn_interrupted = fake_on_turn_interrupted

        # 케이스 1: _interrupted_turns 에 이미 등록된 경우
        logic._interrupted_turns.add('t4')
        await logic.on_turn_end('t4', '답변', 'VAD', 1000, audio=b'\x01\x02' * 100, stt={'source': 'stream'})
        self.assertEqual(events, [])
        self.assertEqual(len(attached), 1)
        self.assertEqual(attached[0][0], 't4')

        # 케이스 2: _interrupted_turns 등록 직전 RoundConflict 발생한 경우(DB에 INTERRUPTION 턴 존재)
        logic._interrupted_turns.clear()
        attached.clear()
        with patch.object(logic, '_answer', side_effect=rounds.RoundConflict('이미 답변한 턴')), \
             patch.object(rounds, 'get_round', return_value={
                 'state': {'turns': [{'id': 't4', 'kind': 'FOLLOWUP'}, {'id': 't5', 'kind': 'INTERRUPTION', 'parent_turn_id': 't4'}]}
             }):
            await logic.on_turn_end('t4', '답변', 'VAD', 1000, audio=b'\x03\x04' * 100, stt={'source': 'stream'})
        self.assertEqual(events, [])
        self.assertEqual(len(attached), 1)
        self.assertEqual(attached[0][0], 't4')


if __name__ == '__main__':
    unittest.main()
