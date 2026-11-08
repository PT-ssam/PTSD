import json
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from app import FRAME_BYTES, serve_session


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

    async def test_rejects_finish_without_audio(self):
        _, error = await self.run_session(self.finish)
        self.assertEqual(error["data"]["code"], "EMPTY_ANSWER")
        self.model.transcribe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
