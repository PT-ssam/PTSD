import asyncio
import json
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from app import FRAME_BYTES, PARTIAL_STEP_BYTES, serve_session


class SessionTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.model = Mock()
        self.ws = AsyncMock()
        self.ws.receive_text.return_value = json.dumps({
            "v": 1, "type": "session.start", "data": {"sessionId": "42"},
        })
        self.finish = json.dumps({"v": 1, "type": "answer.finish", "data": {}})

    async def run_session(self, *messages):
        self.ws.receive.side_effect = [
            {"type": "websocket.receive", "bytes" if isinstance(message, bytes) else "text": message}
            for message in messages
        ] + [{"type": "websocket.disconnect"}]
        await serve_session(self.ws, self.model)
        return [call.args[0] for call in self.ws.send_json.await_args_list]

    async def test_finalizes_two_pcm_frames(self):
        pcm = b"\x01\x00" * (FRAME_BYTES // 2)

        def transcribe(audio, *, language, beam_size):
            self.assertEqual(language, "ko")
            with wave.open(audio, "rb") as wav:
                self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 16_000))
                self.assertEqual(wav.readframes(wav.getnframes()), pcm * 2)
            return iter([SimpleNamespace(text=" 세션 연결 테스트 ")]), None

        self.model.transcribe.side_effect = transcribe
        ready, finalized = await self.run_session(pcm, pcm, self.finish)
        self.assertEqual(ready["type"], "stream.ready")
        self.assertEqual(finalized["type"], "answer.finalized")
        self.assertEqual(finalized["data"]["sessionId"], "42")
        self.assertEqual(finalized["data"]["transcript"], "세션 연결 테스트")
        self.assertEqual(finalized["data"]["receivedBytes"], FRAME_BYTES * 2)
        self.assertGreaterEqual(finalized["data"]["sttMs"], 0)

    async def test_rejects_invalid_pcm_frame(self):
        _, error = await self.run_session(b"\x00", self.finish)
        self.assertEqual(error["data"]["code"], "INVALID_AUDIO_FRAME")
        self.model.transcribe.assert_not_called()

    async def test_publishes_partial_transcripts_before_finish(self):
        incoming = asyncio.Queue()
        outgoing = asyncio.Queue()
        self.ws.receive.side_effect = incoming.get
        self.ws.send_json.side_effect = outgoing.put

        def transcribe(audio, **options):
            with wave.open(audio, "rb") as wav:
                return iter([SimpleNamespace(text=str(wav.getnframes()))]), None

        self.model.transcribe.side_effect = transcribe
        session = asyncio.create_task(serve_session(self.ws, self.model))

        async def next_event():
            return await asyncio.wait_for(outgoing.get(), timeout=3)

        frame = b"\x01\x00" * (FRAME_BYTES // 2)
        try:
            self.assertEqual((await next_event())["type"], "stream.ready")
            for count in (1, 2):
                for _ in range(PARTIAL_STEP_BYTES // FRAME_BYTES):
                    incoming.put_nowait({"type": "websocket.receive", "bytes": frame})
                event = await next_event()
                self.assertEqual(event["type"], "answer.partial")
                self.assertEqual(event["data"]["sessionId"], "42")
                self.assertEqual(event["data"]["receivedBytes"], count * PARTIAL_STEP_BYTES)
                self.assertEqual(event["data"]["transcript"], str(count * PARTIAL_STEP_BYTES // 2))

            incoming.put_nowait({"type": "websocket.receive", "bytes": frame})
            incoming.put_nowait({"type": "websocket.receive", "text": self.finish})
            event = await next_event()
            self.assertEqual(event["type"], "answer.finalized")
            self.assertEqual(event["data"]["receivedBytes"], 2 * PARTIAL_STEP_BYTES + FRAME_BYTES)
        finally:
            incoming.put_nowait({"type": "websocket.disconnect"})
            await asyncio.wait_for(session, timeout=3)

    async def test_rejects_finish_without_audio(self):
        _, error = await self.run_session(self.finish)
        self.assertEqual(error["data"]["code"], "EMPTY_ANSWER")
        self.model.transcribe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
