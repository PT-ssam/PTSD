"""C1: PTSSAM_TTS_PROVIDER=elevenlabs — 키 순환·태그 처리·목소리 대응·폴백 (가짜 HTTP, 네트워크 없음)."""
from __future__ import annotations

import json
import logging
import os
import unittest
from unittest.mock import patch

import httpx

from src import elevenlabs_tts as el
from src.ai_eval import question_audio

KEYS = {'ELEVENLABS_API_KEY': 'k-one', 'ELEVENLABS_API_KEY_2': 'k-two', 'ELEVENLABS_API_KEY_3': 'k-three'}


def _clean_env(**extra) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith('ELEVENLABS_') and k != 'PTSSAM_TTS_PROVIDER'}
    env.update(extra)
    return env


class FakeServer:
    """키별 응답 상태를 정해 두고 요청을 기록한다."""

    def __init__(self, status_by_key: dict[str, int] | None = None, audio: bytes = b'ID3' + b'\x00' * 64):
        self.status_by_key = status_by_key or {}
        self.audio = audio
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status = self.status_by_key.get(request.headers['xi-api-key'], 200)
        if status != 200:
            return httpx.Response(status, json={'detail': {'status': 'quota_exceeded'}})
        return httpx.Response(200, content=self.audio)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def keys_used(self) -> list[str]:
        return [r.headers['xi-api-key'] for r in self.requests]

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content)


class ElevenLabsModuleTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, _clean_env(**KEYS), clear=True)
        self.env.start()
        el._pool = None

    def tearDown(self):
        self.env.stop()
        el._pool = None

    def test_key_pool_order_and_comma_list(self):
        os.environ['ELEVENLABS_API_KEY_10'] = 'k-ten'
        self.assertEqual(el._env_keys(), ['k-one', 'k-two', 'k-three', 'k-ten'])   # 숫자 순(10 이 2 앞에 오지 않음)
        os.environ['ELEVENLABS_API_KEYS'] = 'a, b ,,c'
        self.assertEqual(el._env_keys(), ['a', 'b', 'c'])

    def test_rotation_on_quota_and_cooldown_memory(self):
        server = FakeServer({'k-one': 401, 'k-two': 402})
        with self.assertLogs('ptssam.voice', level=logging.WARNING) as logs:
            clip = el.synthesize('질문입니다', voice_id='v1', client=server.client())
        self.assertEqual(clip.key_index, 3)
        self.assertEqual(server.keys_used(), ['k-one', 'k-two', 'k-three'])
        joined = '\n'.join(logs.output)
        self.assertIn('#1', joined)
        for secret in KEYS.values():                     # 키 값은 로그에 남지 않는다
            self.assertNotIn(secret, joined)
        # 두 번째 호출은 쿨다운 중인 1·2번을 건너뛴다
        el.synthesize('다음 질문', voice_id='v1', client=server.client())
        self.assertEqual(server.keys_used()[-1:], ['k-three'])
        self.assertEqual(len(server.requests), 4)

    def test_429_rotates_and_all_exhausted_raises(self):
        server = FakeServer({'k-one': 429, 'k-two': 429, 'k-three': 401})
        with self.assertLogs('ptssam.voice', level=logging.WARNING):
            with self.assertRaises(el.ElevenLabsError) as ctx:
                el.synthesize('질문', voice_id='v1', client=server.client())
        self.assertEqual(ctx.exception.status, 401)
        with self.assertRaises(el.ElevenLabsError):      # 모두 쿨다운 → 요청 없이 실패
            el.synthesize('질문', voice_id='v1', client=server.client())
        self.assertEqual(len(server.requests), 3)

    def test_400_does_not_rotate(self):
        server = FakeServer({'k-one': 400})
        with self.assertRaises(el.ElevenLabsError):
            el.synthesize('질문', voice_id='bad', client=server.client())
        self.assertEqual(server.keys_used(), ['k-one'])

    def test_request_shape_default_flash_strips_tags(self):
        server = FakeServer()
        el.synthesize('[angry] 측정 [참고] 조건은요? [sighs]', voice_id='vid', mood='angry', client=server.client())
        req = server.requests[0]
        self.assertTrue(req.url.path.endswith('/text-to-speech/vid/stream'))
        self.assertEqual(req.url.params['output_format'], 'mp3_44100_128')
        body = server.body()
        self.assertEqual(body['model_id'], 'eleven_flash_v2_5')     # 감정 모델 미설정 → 기본 모델
        self.assertEqual(body['language_code'], 'ko')
        self.assertEqual(body['text'], '측정 [참고] 조건은요?')    # 영어 태그만 지움

    def test_emotion_model_used_only_with_mood_and_tags_applied(self):
        os.environ['ELEVENLABS_EMOTION_MODEL'] = 'eleven_v3'
        server = FakeServer()
        el.synthesize('근거가 있습니까?', voice_id='v', mood='skeptical', client=server.client())
        self.assertEqual(server.body()['model_id'], 'eleven_v3')
        self.assertEqual(server.body()['text'], '[skeptical] 근거가 있습니까?')
        el.synthesize('[sighs] 근거가 있습니까?', voice_id='v', client=server.client())   # mood 없음 → flash, 태그 제거
        self.assertEqual(server.body()['model_id'], 'eleven_flash_v2_5')
        self.assertEqual(server.body()['text'], '근거가 있습니까?')
        self.assertEqual(el.prepare_text('[angry] 왜요?', 'eleven_v3', 'warm'), '[angry] 왜요?')  # 이미 태그면 그대로

    def test_paid_switch_is_env_only(self):
        os.environ.update({'ELEVENLABS_MODEL': 'eleven_v3', 'ELEVENLABS_API_KEYS': 'paid-key',
                           'ELEVENLABS_VOICE_MAP': json.dumps({'J1': 'korean-voice-id', 'male': 'kr-male'})})
        self.assertEqual(el.voice_for('cedar', 'J1-abc'), 'korean-voice-id')
        self.assertEqual(el.voice_for('onyx', None, gender='male'), el.DEFAULT_VOICE_MAP['onyx'])
        self.assertEqual(el.voice_for(None, None, gender='male'), 'kr-male')
        server = FakeServer()
        clip = el.synthesize_question('질문', 'J1', 'cedar', client=server.client())
        self.assertEqual(server.keys_used(), ['paid-key'])
        self.assertEqual((clip.voice_id, clip.model), ('korean-voice-id', 'eleven_v3'))

    def test_default_voice_map_distinct_and_gender_matched(self):
        ids = {k: el.voice_for(v, k) for k, v in question_audio.JUDGE_VOICES.items()}
        self.assertEqual(len(set(ids.values())), 5)
        self.assertEqual(el.voice_for('cedar'), el.PREMADE['Brian'])
        self.assertEqual(el.voice_for(None, None, gemini_voice='Kore'), el.PREMADE['Lily'])
        self.assertEqual(el.voice_for('unknown'), el.DEFAULT_VOICE_MAP['default'])
        os.environ['ELEVENLABS_VOICE_MAP'] = '{bad json'
        with self.assertLogs('ptssam.voice', level=logging.WARNING):
            self.assertEqual(el.voice_for('cedar'), el.PREMADE['Brian'])

    def test_mood_from_persona_instructions(self):
        from src.ai_eval import modes
        base = question_audio.JUDGE_TTS_INSTRUCTIONS
        self.assertIsNone(el.mood_from_instructions(base))
        self.assertEqual(el.mood_from_instructions(modes.persona_tts_instructions(base, {'attitude': 'hostile'})),
                         'skeptical')
        self.assertEqual(el.mood_from_instructions(modes.persona_tts_instructions(base, {'attitude': 'friendly'})),
                         'warm')
        self.assertIsNone(el.mood_from_instructions(modes.persona_tts_instructions(base, {'attitude': 'neutral'})))

    def test_stream_yields_chunks_and_pcm_format(self):
        server = FakeServer(audio=b'\x01\x02' * 1000)
        chunks = list(el.stream_question('질문', 'J2', client=server.client()))
        self.assertEqual(b''.join(chunks), b'\x01\x02' * 1000)
        self.assertEqual(server.requests[0].url.params['output_format'], 'pcm_24000')



if __name__ == '__main__':
    unittest.main()
