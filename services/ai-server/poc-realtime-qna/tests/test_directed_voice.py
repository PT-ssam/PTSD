"""마스터 오케스트레이터 질문 음성 연출: 우호도 × 이벤트 × 압박 단계 → 감정 · 속도 · 안정도 → ElevenLabs 합성."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from src import elevenlabs_tts as el
from src.ai_eval import master_director as M
from src.ai_eval import session_audio, session_turns


def state(attitudes: dict, turns=()):
    return {'persona_settings': {k: {'attitude': v} for k, v in attitudes.items()}, 'turns': list(turns)}


class DirectionTest(unittest.TestCase):
    def test_attitude_sets_mood_for_each_event(self):
        s = state({'J1': 'friendly', 'J2': 'neutral', 'J3': 'hostile'})
        self.assertEqual(M.direct(s, judge_key='J1', event='QUESTION').mood, 'warm')
        self.assertEqual(M.direct(s, judge_key='J2', event='QUESTION').mood, 'neutral')
        self.assertEqual(M.direct(s, judge_key='J3', event='QUESTION').mood, 'skeptical')
        self.assertEqual(M.direct(s, judge_key='J3', event='FOLLOWUP').mood, 'pressing')
        self.assertEqual(M.direct(s, judge_key='J9', event='QUESTION').attitude, 'neutral')   # 설정 없음 = 중립

    def test_interruption_is_fast_and_heated_for_hostile_judge(self):
        miss = {'judge_key': 'J3', 'judgment': {'status': 'incomplete'}}
        calm = M.direct(state({'J3': 'hostile'}), judge_key='J3', event='INTERRUPTION')
        hostile = M.direct(state({'J3': 'hostile'}, [miss, miss]), judge_key='J3', event='INTERRUPTION')
        friendly = M.direct(state({'J1': 'friendly'}), judge_key='J1', event='INTERRUPTION')
        self.assertEqual((calm.mood, calm.lead_in), ('pressing', '잠깐만요, '))          # 처음 끊을 때는 딴지 수준
        self.assertEqual((hostile.mood, hostile.lead_in), ('angry', '아니, 잠깐만요! '))  # 불충분 2번 뒤에만 화
        self.assertGreater(hostile.speed, 1.1)
        self.assertLess(hostile.stability, friendly.stability)
        self.assertEqual(friendly.lead_in, '말씀 중에 죄송합니다만, ')

    def test_pressure_escalates_after_incomplete_answers(self):
        miss = {'judge_key': 'J3', 'judgment': {'status': 'incomplete'}}
        ok = {'judge_key': 'J3', 'judgment': {'status': 'complete'}}
        moods = [M.direct(state({'J3': 'hostile'}, turns), judge_key='J3', event='FOLLOWUP').mood
                 for turns in ([], [miss], [miss, miss, ok])]
        self.assertEqual(moods, ['pressing', 'pressing', 'pressing'])            # 꼬리질문은 화내지 않는다

    def test_turn_kind_maps_to_event(self):
        s = state({'J2': 'hostile'})
        self.assertEqual(M.direct_turn(s, {'judge_key': 'J2', 'kind': 'INTERRUPTION'}).event, 'INTERRUPTION')
        self.assertEqual(M.direct_turn(s, {'judge_key': 'J2', 'kind': 'FOLLOWUP'}).event, 'FOLLOWUP')
        self.assertEqual(M.direct_turn(s, {'judge_key': 'J2', 'kind': 'QUESTION'}).event, 'QUESTION')


class ElevenLabsDeliveryTest(unittest.TestCase):
    def test_v3_text_gets_head_and_mid_tags_flash_strips_them(self):
        self.assertEqual(el.prepare_text('아니요, 근거가 있습니까, 없습니까?', 'eleven_v3', 'pressing'),
                         '[annoyed] 아니요, [sighs] 근거가 있습니까, 없습니까?')
        self.assertEqual(el.prepare_text('[angry] 잠깐만요!', 'eleven_flash_v2_5', 'angry'), '잠깐만요!')

    def test_engine_sends_voice_settings_emotion_model_and_pcm(self):
        calls = {}

        def fake(text, **kw):
            calls.update(kw, text=text)
            return el.Clip(audio=b'\x00\x01', latency_ms=1, first_byte_ms=1, model=kw['model'],
                           voice_id=kw['voice_id'], key_index=1, text=text)
        delivery = {**M.direct(state({'J3': 'hostile'}), judge_key='J3', event='FOLLOWUP').as_dict(), 'judge_key': 'J3'}
        with patch.dict('os.environ', {'ELEVENLABS_EMOTION_MODEL': 'eleven_v3',
                                       'ELEVENLABS_VOICE_MAP': '{"j3": "korean-voice-3"}'}), \
                patch.object(el, 'synthesize', fake):
            audio = session_audio.elevenlabs_tts('근거가 뭡니까?', 'ash', delivery)
        self.assertEqual(audio, b'\x00\x01')
        self.assertEqual((calls['voice_id'], calls['model'], calls['mood'], calls['output_format']),
                         ('korean-voice-3', 'eleven_v3', 'pressing', 'pcm_24000'))
        self.assertEqual((calls['voice_settings']['speed'], calls['voice_settings']['stability']), (1.05, 0.35))

    def test_neutral_question_uses_fast_model_and_persona_voice(self):
        calls = {}

        def fake(text, **kw):
            calls.update(kw)
            return el.Clip(audio=b'', latency_ms=1, first_byte_ms=1, model=kw['model'], voice_id=kw['voice_id'],
                           key_index=1, text=text)
        delivery = {**M.direct({}, judge_key='J2', event='QUESTION').as_dict(), 'judge_key': 'J2'}
        with patch.dict('os.environ', {'ELEVENLABS_EMOTION_MODEL': 'eleven_v3', 'ELEVENLABS_MODEL': 'eleven_flash_v2_5',
                                       'ELEVENLABS_VOICE_MAP': '{"ash": "v-ash"}'}), \
                patch.object(el, 'synthesize', fake):
            session_audio.elevenlabs_tts('질문', 'ash', delivery)
        self.assertEqual((calls['voice_id'], calls['model']), ('v-ash', 'eleven_flash_v2_5'))

    @patch.object(session_audio, 'silero_vad_factory', lambda: (lambda: (lambda frame: False)))
    def test_directed_engine_always_present_unless_tts_off(self):
        # 감정 연출은 항상 켠다: ElevenLabs(키 있을 때) → OpenAI 말투 지시. 순서는 test_tts_emotion 에서 본다.
        for provider, configured in (('elevenlabs', True), ('elevenlabs', False), ('openai', True)):
            with patch.dict('os.environ', {'PTSSAM_TTS_PROVIDER': provider, 'PTSSAM_TTS': 'on'}), \
                    patch.object(el, 'configured', lambda c=configured: c):
                self.assertIsNotNone(session_audio.default_engines().synthesize_directed)
        with patch.dict('os.environ', {'PTSSAM_TTS': 'off'}):
            self.assertIsNone(session_audio.default_engines().synthesize_directed)


class TurnDeliveryTest(unittest.TestCase):
    def test_outgoing_question_carries_delivery_but_not_in_contract_data(self):
        delivery = session_turns._delivery(state({'J1': 'friendly'}), {'judge_key': 'J1', 'kind': 'QUESTION'})
        self.assertEqual((delivery['mood'], delivery['judge_key']), ('warm', 'J1'))


if __name__ == '__main__':
    unittest.main()
