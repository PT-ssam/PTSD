"""Deepgram Nova-3 스트리밍 전사(가짜 소켓, 네트워크 없음)."""
from __future__ import annotations

import asyncio
import json
import os
import unittest
from unittest.mock import patch

from src.ai_eval import deepgram_stt, session_audio

class FakeSocket:
    """Deepgram WS 흉내: 오디오를 모으고, CloseStream 을 받으면 확정 결과 두 개와 Metadata 를 보낸다."""

    def __init__(self, finals=('안녕하세요', 'UAT 기준입니다')):
        self.sent: list = []
        self.finals = finals
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.closed = False

    async def send(self, message):
        self.sent.append(message)
        if isinstance(message, bytes) and len(self.sent) == 1:
            await self.inbox.put(json.dumps({'type': 'Results', 'is_final': False, 'start': 0.0,
                                             'channel': {'alternatives': [{'transcript': '안녕'}]}}))
        if isinstance(message, str) and json.loads(message)['type'] == 'CloseStream':
            for i, text in enumerate(self.finals):
                await self.inbox.put(json.dumps({'type': 'Results', 'is_final': True, 'start': float(i),
                                                 'channel': {'alternatives': [{'transcript': text}]}}))
            await self.inbox.put(json.dumps({'type': 'Metadata', 'request_id': 'x'}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.closed:
            raise StopAsyncIteration
        return await self.inbox.get()

    async def close(self):
        self.closed = True


class KeytermTest(unittest.TestCase):
    def test_acronyms_first_numbers_dropped_fixed_terms_kept(self):
        with patch.dict(os.environ, {'PTSSAM_STT_KEYTERMS': 'PT쌤, UAT'}):
            terms = deepgram_stt.select_keyterms(['정합성', '152량', 'DW/DSS', '데이터 웨어하우스', 'SER-004', 'uat', '99.5%'])
        self.assertEqual(terms, ['PT쌤', 'UAT', 'DW/DSS', 'SER-004', '정합성', '데이터 웨어하우스'])
        self.assertEqual(len(deepgram_stt.select_keyterms([f'T{i}X' for i in range(80)], limit=50)), 50)

    def test_request_options_follow_experiment(self):
        stream = dict((k, v) for k, v in deepgram_stt.params(['UAT'], stream=True) if k != 'keyterm')
        self.assertEqual((stream['model'], stream['language'], stream['encoding'], stream['sample_rate'],
                          stream['endpointing'], stream['smart_format']), ('nova-3', 'ko', 'linear16', 16000, 300, 'false'))
        self.assertIn(('keyterm', 'UAT'), deepgram_stt.params(['UAT'], stream=False))
        self.assertNotIn('encoding', dict(deepgram_stt.params([], stream=False)))


class StreamTest(unittest.TestCase):
    def test_finish_joins_final_segments_and_reports_partials(self):
        sock = FakeSocket()
        partials = []

        async def run():
            async def connect(url):
                self.assertIn('keyterm=UAT', url)
                return sock

            async def on_partial(text):
                partials.append(text)
            stream = deepgram_stt.DeepgramStream(['UAT'], on_partial=on_partial, connect=connect)
            stream.start()
            stream.send(b'\x01\x00' * 1600)
            stream.send(b'\x02\x00' * 1600)
            return await stream.finish(timeout=2), stream
        text, stream = asyncio.run(run())
        self.assertEqual(text, '안녕하세요 UAT 기준입니다')
        self.assertEqual(stream.bytes_sent, 6400)
        self.assertEqual([json.loads(m)['type'] for m in sock.sent if isinstance(m, str)], ['Finalize', 'CloseStream'])
        self.assertEqual(partials[0], '안녕')
        self.assertEqual(partials[-1], '안녕하세요 UAT 기준입니다')

    def test_connect_failure_raises_for_fallback(self):
        async def run():
            async def connect(url):
                raise OSError('down')
            stream = deepgram_stt.DeepgramStream([], connect=connect)
            stream.start()
            stream.send(b'\x00\x00' * 100)
            await stream.finish(timeout=1)
        with self.assertRaises(deepgram_stt.DeepgramError):
            asyncio.run(run())


class EngineSelectionTest(unittest.TestCase):
    @patch.object(session_audio, 'silero_vad_factory', lambda: (lambda: (lambda frame: False)))
    def test_deepgram_is_default_with_key_and_sensevoice_without(self):
        with patch.dict(os.environ, {'DEEPGRAM_API_KEY': 'k', 'PTSSAM_SESSION_STT': ''}):
            engines = session_audio.default_engines()
            self.assertIs(engines.transcribe, session_audio.deepgram_transcribe)
            self.assertIs(engines.stream_factory, deepgram_stt.open_stream)
            with patch.dict(os.environ, {'PTSSAM_DEEPGRAM_STREAM': 'off'}):
                self.assertIsNone(session_audio.default_engines().stream_factory)
            with patch.dict(os.environ, {'PTSSAM_SESSION_STT': 'sensevoice'}):
                self.assertIs(session_audio.default_engines().transcribe, session_audio.sensevoice_transcribe)
        with patch.dict(os.environ, {'DEEPGRAM_API_KEY': '', 'PTSSAM_SESSION_STT': 'deepgram'}):
            engines = session_audio.default_engines()
            self.assertIs(engines.transcribe, session_audio.sensevoice_transcribe)
            self.assertIsNone(engines.stream_factory)

    def test_rest_failure_falls_back_to_sensevoice(self):
        def broken(pcm, keyterms=()):
            raise deepgram_stt.DeepgramError('down')
        with patch.object(deepgram_stt, 'transcribe_pcm', broken), \
                patch.object(session_audio, 'sensevoice_transcribe', lambda pcm: '로컬 전사'):
            self.assertEqual(session_audio.deepgram_transcribe(b'\x00' * 32000), '로컬 전사')

    def test_wav_wrapper_and_short_audio(self):
        self.assertEqual(deepgram_stt.transcribe_pcm(b'\x00' * 100), '')
        wav = deepgram_stt.wav_bytes(b'\x00\x00' * 160)
        self.assertEqual(wav[:4], b'RIFF')


if __name__ == '__main__':
    unittest.main()
