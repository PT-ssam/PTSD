"""위원 목소리 배정: 성별 × 나이대(청년·중년·장년) × 우호도 → 한국어 ElevenLabs 목소리."""
import json
import os
import unittest
from unittest.mock import patch

from src import elevenlabs_tts as el
from src import voice_casting as V
from src.ai_eval import be_jobs


class CastTest(unittest.TestCase):
    def test_age_from_avatar_then_position(self):
        self.assertEqual(V.age_of({'ageGroup': '청년', 'position': 'C_LEVEL'}), '청년')
        self.assertEqual(V.age_of({'position': 'C_LEVEL'}), '장년')
        self.assertEqual(V.age_of({'position': 'PRACTITIONER'}), '청년')
        self.assertEqual(V.age_of({}), '중년')

    def test_panel_gets_distinct_voices_matching_gender_and_age(self):
        profiles = {'26': {'gender': 'FEMALE', 'position': 'PROFESSOR', 'affinity': 'NEUTRAL'},
                    '27': {'gender': 'MALE', 'position': 'PRACTITIONER', 'affinity': 'CHALLENGING'},
                    '28': {'gender': 'FEMALE', 'position': 'PRACTITIONER', 'affinity': 'FRIENDLY'},
                    '29': {'gender': 'MALE', 'position': 'C_LEVEL', 'affinity': 'CHALLENGING'},
                    '30': {'gender': 'MALE', 'position': 'TEAM_LEAD', 'affinity': 'FRIENDLY'}}
        out = V.cast(profiles)
        voices = V.catalog()
        self.assertEqual(len(set(out.values())), 5)                       # 겹치지 않는다
        for pid, key in out.items():
            self.assertEqual(voices[key]['gender'], profiles[pid]['gender'])
            self.assertIn(V.age_of(profiles[pid]) if V.age_of(profiles[pid]) != '장년' else '장년',
                          voices[key]['ages'] + (('장년',) if '중년' in voices[key]['ages'] else ()))
        self.assertEqual(out['29'], 'dembo')                               # 장년 · 공격형 남성 → native hostile 장년
        self.assertIn(voices[out['28']]['attitudes'][0], ('friendly',))   # 청년 우호 여성 → 다정한 목소리
        self.assertEqual(voices[out['27']]['ages'], ('청년',))

    def test_voice_pack_from_be_wins(self):
        out = V.cast({'1': {'gender': 'MALE', 'position': 'C_LEVEL', 'voicePackId': 'Saja'}})
        self.assertEqual(out['1'], 'saja')

    def test_more_seats_than_voices_reuses_same_gender(self):
        profiles = {str(i): {'gender': 'MALE', 'position': 'TEAM_LEAD'} for i in range(8)}
        out = V.cast(profiles)
        self.assertTrue(all(V.catalog()[k]['gender'] == 'MALE' for k in out.values()))
        self.assertEqual(len(set(out.values())), 8)                        # 남성 목소리가 8개보다 많아 모두 다르다
        many = V.cast({str(i): {'gender': 'MALE', 'position': 'TEAM_LEAD'} for i in range(20)})
        males = sum(1 for v in V.catalog().values() if v['gender'] == 'MALE')
        self.assertEqual(len(set(many.values())), males)                   # 남성을 다 쓰고 나서 겹침 허용

    def test_extra_voices_from_env(self):
        extra = {'grandpa': {'id': 'VOICE123', 'gender': 'male', 'ages': ['장년'], 'attitudes': ['neutral']}}
        with patch.dict(os.environ, {'ELEVENLABS_KOREAN_VOICES': json.dumps(extra)}):
            self.assertIn('grandpa', V.catalog())                          # 환경변수 목소리가 목록에 더해진다
            self.assertEqual(V.cast({'1': {'gender': 'MALE', 'position': 'C_LEVEL', 'voicePackId': 'grandpa'}})['1'],
                             'grandpa')
            self.assertEqual(V.voice_id('grandpa'), 'VOICE123')


class LookupTest(unittest.TestCase):
    def test_elevenlabs_uses_korean_voice_and_openai_falls_back_by_gender(self):
        self.assertEqual(el.voice_for('yohan', 'J1'), V.KOREAN_VOICES['yohan']['id'])
        self.assertEqual(el.voice_for('marin', 'J2'), el.DEFAULT_VOICE_MAP['marin'])     # 예전 값은 그대로
        self.assertEqual((V.openai_voice('wisdom'), V.openai_voice('yohan'), V.openai_voice('ash')),
                         ('marin', 'cedar', 'ash'))


class ProfilesTest(unittest.TestCase):
    def test_latest_persona_job_body_gives_profile(self):
        rows = [{'seq': 1, 'body_json': json.dumps({'personas': [{'personaId': 7, 'gender': 'MALE', 'position': 'X'}]})},
                {'seq': 2, 'body_json': json.dumps({'personas': [{'personaId': 7, 'gender': 'FEMALE',
                                                                  'position': 'C_LEVEL', 'affinity': 'NEUTRAL',
                                                                  'ageGroup': '장년'}]})}]
        with patch.object(be_jobs.PERSONA_JOBS, 'list', return_value=rows):
            self.assertEqual(be_jobs.persona_profiles([7]), {'7': {'gender': 'FEMALE', 'position': 'C_LEVEL',
                                                                   'affinity': 'NEUTRAL', 'ageGroup': '장년'}})


if __name__ == '__main__':
    unittest.main()


class SessionVoiceTest(unittest.TestCase):
    def test_tts_voice_is_used_for_speech_but_not_sent_in_ready(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.ai_eval import session_audio as SA
        from tests.test_session_audio import Engines, FakeTurns, start_message

        class KoreanTurns(FakeTurns):
            async def on_session_start(self, ctx):
                ready = await super().on_session_start(ctx)
                ready['personas'][0]['ttsVoice'] = 'yohan'
                return ready
        engines = Engines()
        app = FastAPI()
        app.include_router(SA.create_router(handler_factory=lambda t: KoreanTurns(t), engines_factory=engines.build))
        env = {'DOCUMENT_JOB_DISPATCH_TOKEN': 'ws-token', 'PTSSAM_INTERNAL_TOKEN': '', 'PTSSAM_NO_SPEECH_SEC': '30'}
        with patch.dict(os.environ, env), TestClient(app).websocket_connect(
                SA.WS_PATH, headers={'Authorization': 'Bearer ws-token'}) as ws:
            ws.send_text(start_message())
            ready = ws.receive_json()
            self.assertEqual(ready['type'], 'session.ready')
            self.assertEqual(ready['data']['personas'][0], {'personaId': '7', 'voice': 'cedar'})
            self.assertEqual(ws.receive_json()['type'], 'question.ask')
            ws.receive_bytes()
        self.assertEqual(engines.voices, ['yohan'])
