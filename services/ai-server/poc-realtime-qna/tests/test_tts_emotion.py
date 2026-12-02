"""우호도 · 압박 단계 → 질문 음성 감정: ElevenLabs 감정 태그, 실패하거나 없으면 OpenAI 말투 지시."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from src import elevenlabs_tts as el
from src.ai_eval import master_director as MD
from src.ai_eval import session_audio as SA


def state(attitude, misses=0):
    turns = [{'judge_key': 'J1', 'judgment': {'status': 'incomplete'}} for _ in range(misses)]
    return {'persona_settings': {'J1': {'attitude': attitude}}, 'turns': turns}


class InstructionsTest(unittest.TestCase):
    def test_attitude_and_pressure_change_mood_and_instructions(self):
        friendly = MD.direct(state('friendly'), judge_key='J1', event='QUESTION')
        hostile = MD.direct(state('hostile', misses=2), judge_key='J1', event='INTERRUPTION')
        self.assertEqual((friendly.mood, hostile.mood), ('warm', 'angry'))
        self.assertIn('warm', MD.tts_instructions(friendly.as_dict()))
        text = MD.tts_instructions(hostile.as_dict())
        self.assertIn('sharp', text)
        self.assertIn('faster', text)                     # speed 1.2
        self.assertIn('never rude', text)
        self.assertIn('neutral', MD.tts_instructions(None))

    def test_v3_adds_tags_and_flash_strips_them(self):
        with mock.patch.dict(os.environ, {'ELEVENLABS_EMOTION_MODEL': 'eleven_v3', 'ELEVENLABS_MODEL': ''}):
            self.assertEqual(el.model_for('angry'), 'eleven_v3')
            self.assertEqual(el.model_for(None), el.DEFAULT_MODEL)       # 중립은 빠른 flash
        self.assertTrue(el.prepare_text('왜 그렇죠?', 'eleven_v3', 'angry').startswith('[angry]'))
        self.assertEqual(el.prepare_text('[angry] 왜 그렇죠?', el.DEFAULT_MODEL, 'angry'), '왜 그렇죠?')
        with mock.patch.dict(os.environ, {'ELEVENLABS_EMOTION_MODEL': ''}):
            self.assertEqual(el.model_for('angry'), el.DEFAULT_MODEL)   # 예전 dev: 태그가 지워졌다

    def test_v4_models_keep_tags(self):
        for model in ('eleven_v4_turbo', 'eleven_v4', 'eleven_v3_conversational'):
            self.assertTrue(el.supports_tags(model), model)
            self.assertTrue(el.prepare_text('근거가 있습니까?', model, 'skeptical').startswith('[skeptical]'))
        for model in ('eleven_flash_v2_5', 'eleven_multilingual_v2', 'eleven_turbo_v2_5', ''):
            self.assertFalse(el.supports_tags(model), model)
        with mock.patch.dict(os.environ, {'ELEVENLABS_EMOTION_MODEL': 'eleven_v4_turbo',
                                          'ELEVENLABS_MODEL': 'eleven_v4_turbo'}):
            self.assertEqual((el.model_for('angry'), el.model_for(None)), ('eleven_v4_turbo', 'eleven_v4_turbo'))

    def test_speed_is_sent_only_to_models_that_use_it(self):
        delivery = {'mood': 'pressing', 'speed': 1.1, 'stability': 0.35}
        for model, has_speed in (('eleven_v4_turbo', False), ('eleven_v3', True), ('eleven_flash_v2_5', True)):
            calls = []
            fake = lambda text, **kw: calls.append(kw) or SimpleNamespace(audio=b'pcm')
            with mock.patch.dict(os.environ, {'ELEVENLABS_EMOTION_MODEL': model, 'ELEVENLABS_MODEL': model}), \
                    mock.patch.object(el, 'synthesize', fake):
                self.assertEqual(SA.elevenlabs_tts('근거가 있습니까?', None, delivery), b'pcm')
            self.assertEqual('speed' in calls[0]['voice_settings'], has_speed, model)
            self.assertEqual(calls[0]['voice_settings']['stability'], 0.35)


class OpenAiInstructionsTest(unittest.TestCase):
    def speech(self, model):
        calls = []
        client = SimpleNamespace(audio=SimpleNamespace(speech=SimpleNamespace(
            create=lambda **kw: calls.append(kw) or SimpleNamespace(read=lambda: b'pcm'))))
        with mock.patch.dict(os.environ, {'PTSSAM_TTS_MODEL': model}), \
                mock.patch('openai.OpenAI', return_value=client):
            self.assertEqual(SA.openai_tts_directed('질문', 'marin', {'mood': 'skeptical'}), b'pcm')
        return calls[0]

    def test_instructions_sent_only_to_models_that_take_them(self):
        self.assertIn('skeptical', self.speech('gpt-4o-mini-tts')['instructions'])
        self.assertNotIn('instructions', self.speech('tts-1'))


class ChainTest(unittest.TestCase):
    def test_falls_back_in_order_and_raises_when_all_fail(self):
        calls = []

        def broken(text, voice, delivery):
            calls.append('el')
            raise RuntimeError('quota')

        def openai(text, voice, delivery):
            calls.append(('oa', delivery['mood']))
            return b'pcm'
        self.assertEqual(SA.chain_directed(broken, openai)('q', None, {'mood': 'angry'}), b'pcm')
        self.assertEqual(calls, ['el', ('oa', 'angry')])
        with self.assertRaises(RuntimeError):
            SA.chain_directed(broken)('q', None, {})

    def engines(self, env, configured=True):
        with mock.patch.dict(os.environ, {'PTSSAM_TTS': 'on', 'PTSSAM_SESSION_STT': 'sensevoice', **env}), \
                mock.patch.object(SA, 'silero_vad_factory', return_value=lambda: None), \
                mock.patch.object(el, 'configured', return_value=configured), \
                mock.patch.object(SA, 'elevenlabs_tts', side_effect=RuntimeError('down')) as eleven, \
                mock.patch.object(SA, 'openai_tts_directed', return_value=b'oa') as openai:
            engines = SA.default_engines()
            pcm = engines.synthesize_directed('q', None, {'mood': 'warm'})
        return pcm, eleven.call_count, openai.call_count

    def test_default_engines_always_direct_emotion(self):
        self.assertEqual(self.engines({'PTSSAM_TTS_PROVIDER': 'elevenlabs'}), (b'oa', 1, 1))
        self.assertEqual(self.engines({'PTSSAM_TTS_PROVIDER': 'elevenlabs'}, configured=False), (b'oa', 0, 1))
        self.assertEqual(self.engines({'PTSSAM_TTS_PROVIDER': 'openai'}), (b'oa', 0, 1))


if __name__ == '__main__':
    unittest.main()
