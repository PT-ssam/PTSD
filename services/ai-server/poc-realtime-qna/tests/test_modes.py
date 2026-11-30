"""Round modes (실전·커스텀·연습): persona validation, voice mapping, persona → TTS instructions, section filter,
and the round API wiring (mode stored on the round, judgment inputs unchanged). Temp DB, fake AI/TTS only."""
import json
import os
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import modes, question_store, round_reports, rounds
from src.ai_eval.lab_auth import auth_middleware, router as auth_router
from tests.test_rounds import FakeGateway, FakeProvider, make_analysis

BASE = 'BASE INSTRUCTIONS.'
JUDGE_KEYS = ['J1', 'J2', 'J3', 'J4', 'J5']


class PersonaSettingsTest(unittest.TestCase):
    def test_empty_values_are_dropped(self):
        settings = modes.normalize_persona_settings(
            {'J1': {'gender': 'female', 'seniority': '', 'attitude': None}, 'J2': {}, 'J3': None}, JUDGE_KEYS)
        self.assertEqual(settings, {'J1': {'gender': 'female'}})

    def test_unknown_values_and_judges_are_rejected(self):
        with self.assertRaises(ValueError):
            modes.normalize_persona_settings({'J9': {'gender': 'male'}}, JUDGE_KEYS)
        with self.assertRaises(ValueError):
            modes.normalize_persona_settings({'J1': {'attitude': 'angry'}}, JUDGE_KEYS)
        with self.assertRaises(ValueError):
            modes.normalize_persona_settings({'J1': {'seniority': '회장'}}, JUDGE_KEYS)

    def test_mode_defaults_to_real(self):
        self.assertEqual(modes.normalize_mode(None), 'real')
        self.assertEqual(modes.normalize_mode(''), 'real')
        with self.assertRaises(ValueError):
            modes.normalize_mode('arcade')

    def test_label(self):
        self.assertEqual(modes.persona_label({'gender': 'female', 'seniority': '부장', 'department': '품질',
                                              'attitude': 'hostile'}), '부장 · 품질 부서 · 비우호 · 여성')
        self.assertEqual(modes.persona_label({}), '기본 설정')


class VoiceAssignmentTest(unittest.TestCase):
    defaults = {'J1': 'cedar', 'J2': 'marin', 'J3': 'ash', 'J4': 'coral', 'J5': 'sage'}

    def test_defaults_kept_without_gender_or_when_it_matches(self):
        self.assertEqual(modes.assign_voices({}, self.defaults), self.defaults)
        self.assertEqual(modes.assign_voices({'J1': {'gender': 'male'}, 'J2': {'gender': 'female'}}, self.defaults),
                         self.defaults)

    def test_gender_switch_picks_unused_voice_of_that_gender(self):
        voices = modes.assign_voices({'J1': {'gender': 'female'}, 'J2': {'gender': 'male'}}, self.defaults)
        self.assertIn(voices['J1'], modes.FEMALE_VOICES)
        self.assertIn(voices['J2'], modes.MALE_VOICES)
        self.assertEqual(len(set(voices.values())), 5, voices)   # seats stay distinguishable

    def test_all_female_still_distinct(self):
        voices = modes.assign_voices({k: {'gender': 'female'} for k in JUDGE_KEYS}, self.defaults)
        self.assertTrue(all(v in modes.FEMALE_VOICES for v in voices.values()))
        self.assertEqual(len(set(voices.values())), 5)

    def test_default_voice_map_matches_web_demo(self):
        self.assertEqual(modes.FALLBACK_DEFAULT_VOICES, self.defaults)


class PersonaTtsTest(unittest.TestCase):
    def test_no_persona_keeps_base(self):
        self.assertEqual(modes.persona_tts_instructions(BASE, {}), BASE)

    def test_attitudes_map_to_tone(self):
        friendly = modes.persona_tts_instructions(BASE, {'attitude': 'friendly'})
        hostile = modes.persona_tts_instructions(BASE, {'attitude': 'hostile'})
        neutral = modes.persona_tts_instructions(BASE, {'attitude': 'neutral'})
        self.assertTrue(friendly.startswith(BASE) and 'warm' in friendly and 'encouraging' in friendly)
        self.assertIn('skeptical', hostile)
        self.assertIn('polite', hostile)            # pressing, but never abusive
        self.assertIn('no sarcasm, insults', hostile)
        self.assertIn('neutral', neutral)

    def test_seniority_and_department(self):
        text = modes.persona_tts_instructions(BASE, {'seniority': '임원', 'department': '구매'})
        self.assertIn('executive', text)
        self.assertIn('구매', text)

    def test_resolve_tts_only_for_custom_rounds(self):
        state = {'mode': 'custom', 'persona_settings': {'J1': {'attitude': 'hostile'}}, 'persona_voices': {'J1': 'shimmer', 'J2': 'marin'}}
        voice, instructions = modes.resolve_tts(state, 'J1', BASE)
        self.assertEqual(voice, 'shimmer')
        self.assertIn('skeptical', instructions)
        self.assertEqual(modes.resolve_tts(state, 'J2', BASE), ('marin', BASE))   # default persona, same voice
        self.assertIsNone(modes.resolve_tts({'mode': 'real'}, 'J1', BASE))
        self.assertIsNone(modes.resolve_tts({}, 'J1', BASE))                       # old rounds: no mode key


class WordingTest(unittest.TestCase):
    def test_lead_in_is_deterministic_and_keeps_question(self):
        q = '오렌지라인 기본 물량은 몇 량입니까?'
        a = modes.spoken_text(q, {'attitude': 'hostile'}, seed='q1')
        self.assertEqual(a, modes.spoken_text(q, {'attitude': 'hostile'}, seed='q1'))
        self.assertTrue(a.endswith(q) and a != q)
        self.assertTrue(any(a.startswith(lead) for lead in modes.LEAD_INS['hostile']))
        self.assertEqual(modes.spoken_text(q, {'attitude': 'neutral'}, seed='q1'), q)
        self.assertEqual(modes.spoken_text(q, {'gender': 'male'}, seed='q1'), q)

    def test_decorate_turn_keeps_original_text(self):
        state = {'mode': 'custom', 'persona_settings': {'J1': {'attitude': 'friendly'}}}
        turn = {'judge_key': 'J1', 'question_id': 'q1', 'text': '질문입니다?'}
        modes.decorate_turn(state, turn)
        self.assertEqual(turn['text'], '질문입니다?')
        self.assertTrue(turn['spoken_text'].endswith('질문입니다?'))
        other = {'judge_key': 'J2', 'question_id': 'q2', 'text': '질문?'}
        modes.decorate_turn(state, other)
        self.assertNotIn('spoken_text', other)

    def test_speech_item_matches_decorated_turn(self):
        rid = 'round-x'
        state = {'mode': 'custom', 'persona_settings': {'J3': {'attitude': 'hostile'}}, 'persona_voices': {'J3': 'ash'}}
        modes.remember(rid, state)
        turn = {'judge_key': 'J3', 'question_id': 'q7', 'text': '왜 그렇습니까?'}
        modes.decorate_turn(state, turn)
        with patch.object(modes, '_base_instructions', lambda: BASE):
            from_queue = modes.speech_item(rid, '왜 그렇습니까?', 'J3', seed='q7')
            from_turn = modes.turn_speech(rid, turn)
        self.assertEqual(from_queue, from_turn)   # prefetch warms exactly the clip playback will request
        self.assertEqual(from_queue[2][0], 'ash')


class SectionFilterTest(unittest.TestCase):
    def test_sections_count_grounded_questions(self):
        analysis = make_analysis()
        sections = {s['key']: s for s in modes.sections(analysis)}
        self.assertEqual(sections['I1']['question_count'], 3)
        self.assertEqual(sections['I2']['question_count'], 2)
        self.assertEqual(sections['I3']['question_count'], 0)
        self.assertEqual(sections['I1']['judge_name'], 'J2 위원')

    def test_prepare_and_filter(self):
        analysis = make_analysis()
        state = modes.prepare_round(analysis, {'mode': 'practice', 'section_key': 'I2'})
        self.assertEqual(state['practice']['section_name'], '데이터 아키텍처')
        kept = modes.filter_questions(analysis['questions'], state)
        self.assertEqual({q['item_key'] for q in kept}, {'I2'})
        self.assertEqual(modes.filter_questions(analysis['questions'], {'mode': 'real'}), analysis['questions'])
        with self.assertRaises(ValueError):
            modes.prepare_round(analysis, {'mode': 'practice', 'section_key': 'I3'})   # no grounded questions
        with self.assertRaises(ValueError):
            modes.prepare_round(analysis, {'mode': 'practice'})

    def test_public_mode_for_old_rounds(self):
        self.assertEqual(modes.public_mode({'judges': []}), {'mode': 'real', 'mode_label': '실전 모드'})

    def test_practice_round_applies_personas(self):
        analysis = make_analysis()
        state = modes.prepare_round(analysis, {'mode': 'practice', 'section_key': 'I2',
                                               'personas': {'J2': {'attitude': 'hostile', 'gender': 'female'}}})
        state['judges'] = analysis['judges']
        self.assertEqual(modes.persona_for(state, 'J2')['attitude'], 'hostile')
        self.assertIsNotNone(modes.voice_for(state, 'J2'))
        public = modes.public_mode(state)
        self.assertEqual(public['mode_label'], '연습 모드')
        self.assertIn('practice', public)
        self.assertTrue(any(p['customized'] for p in public['personas']))
        plain = modes.prepare_round(analysis, {'mode': 'practice', 'section_key': 'I2'})   # no personas → default voices
        self.assertEqual(modes.persona_for(plain, 'J2'), {})

    def test_practice_by_judges_and_role_and_real_personas(self):
        # 11.16 시안: 연습 · 일부 위원만(judge_keys), 직책(role), 실전 모드에도 심사위원 설정 적용
        analysis = make_analysis()
        askers = {q.get('asker') for q in analysis['questions'] if q.get('asker')}
        key = sorted(askers)[0]
        state = modes.prepare_round(analysis, {'mode': 'practice', 'judge_keys': [key],
                                               'personas': {key: {'role': '대학 교수', 'attitude': 'friendly'}}})
        self.assertEqual(state['practice']['judge_keys'], [key])
        pooled = [{**q, 'asker': q.get('asker')} for q in analysis['questions']]
        self.assertTrue(all(q['asker'] == key for q in modes.filter_questions(pooled, state)))
        self.assertEqual(modes.persona_for(state, key)['role'], '대학 교수')
        with self.assertRaises(ValueError):
            modes.prepare_round(analysis, {'mode': 'practice', 'judge_keys': ['J9']})
        with self.assertRaises(ValueError):
            modes.normalize_persona_settings({'J1': {'role': '회장'}}, JUDGE_KEYS)
        real = modes.prepare_round(analysis, {'mode': 'real', 'personas': {'J1': {'attitude': 'hostile'}}})
        self.assertEqual(modes.persona_for(real, 'J1')['attitude'], 'hostile')
        self.assertEqual(modes.persona_for(modes.prepare_round(analysis, {'mode': 'real'}), 'J1'), {})
        self.assertEqual(modes.options_catalog()['roles'], ['실무진', '팀장', '임원', '대학교수'])   # v6 시안 직책(옛 직책은 계속 받음)

    def test_custom_key_is_labelled_practice_and_hidden_from_catalog(self):
        self.assertEqual(modes.public_mode({'mode': 'custom', 'judges': []})['mode_label'], '연습 모드')
        self.assertEqual([m['key'] for m in modes.options_catalog()['modes']], ['real', 'practice'])


class ModeRoundApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3',
                                           'PTSSAM_VECTOR_BACKEND': 'sqlite',
                                           'PTSSAM_VECTOR_DB_PATH': self.tmp.name + '/vectors.sqlite3',
                                           'PTSSAM_FINAL_STT_MODEL': 'off', 'PTSSAM_QUESTION_STORE': 'memory',
                                           'PTSSAM_NEXT_SELECT': 'off'})
        self.env.start()
        question_store.reset_for_tests()
        FakeGateway.judgment_statuses, FakeGateway.status_by_question = [], {}
        FakeGateway.judge_gate, FakeGateway.select_plan, FakeGateway.claim_plan = None, None, None
        FakeGateway.calls, FakeGateway.requests, FakeGateway.dynamic_count = [], [], 0
        self.tts_calls = []
        rounds._prefetched.clear()
        self.patches = [patch.object(rounds, 'configured_gateway', FakeGateway),
                        patch.object(round_reports, 'configured_gateway', FakeGateway),
                        patch.object(rounds, 'configured_embedding_provider', FakeProvider),
                        patch.object(round_reports, 'configured_embedding_provider', FakeProvider),
                        patch.object(rounds, '_spawn', lambda target, *args: target(*args)),
                        patch.object(rounds, '_synthesize', self.fake_tts),
                        patch.object(modes, '_base_instructions', lambda: BASE),
                        patch.object(modes, 'default_voices', lambda: dict(VoiceAssignmentTest.defaults))]
        for item in self.patches:
            item.start()
        app = FastAPI()
        app.middleware('http')(auth_middleware)
        app.include_router(auth_router)
        app.include_router(rounds.router)
        self.client = TestClient(app)
        self.assertEqual(self.client.post('/api/auth/register', json={'email': 'm@example.com', 'password': 'correct horse battery staple'}).status_code, 200)
        self.owner = self.client.get('/api/auth/me').json()['user']['id']
        self.project_id = str(uuid.uuid4())
        with rounds._db() as db:
            db.execute('INSERT INTO lab_projects(id,title,owner_id,status,analysis_json) VALUES(?,?,?,?,?)',
                       (self.project_id, '모드 테스트', self.owner, 'READY', json.dumps(make_analysis(), ensure_ascii=False)))

    def fake_tts(self, text, judge_key, tts=None):
        self.tts_calls.append((text, judge_key, tts, threading.current_thread().name))
        return b'mp3'

    def tearDown(self):
        for round_id in list(rounds._bg_futures):
            rounds.wait_background(round_id, timeout=10)
        rounds.wait_prefetch(10)
        for item in self.patches:
            item.stop()
        self.client.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_empty_body_is_real_mode(self):
        res = self.client.post(f'/api/proposals/{self.project_id}/rounds', json={})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['mode_info']['mode'], 'real')
        no_body = self.client.post(f'/api/proposals/{self.project_id}/rounds')
        self.assertEqual(no_body.status_code, 200, no_body.text)
        state = rounds.get_round(no_body.json()['round_id'], self.owner)['state']
        self.assertEqual(state['mode'], 'real')
        self.assertEqual(len(state['questions']), 6)

    def test_practice_round_only_asks_the_section(self):
        res = self.client.post(f'/api/proposals/{self.project_id}/rounds', json={'mode': 'practice', 'section_key': 'I1'})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        state = rounds.get_round(body['round_id'], self.owner)['state']
        self.assertEqual({q['item_key'] for q in state['questions']}, {'I1'})
        self.assertEqual(body['mode_info']['practice']['section_key'], 'I1')
        snap = self.client.get(f"/api/rounds/{body['round_id']}").json()
        self.assertEqual(snap['mode_info']['mode'], 'practice')
        bad = self.client.post(f'/api/proposals/{self.project_id}/rounds', json={'mode': 'practice', 'section_key': 'I3'})
        self.assertEqual(bad.status_code, 422)

    def test_practice_round_by_judges_and_dashboard_mode(self):
        res = self.client.post(f'/api/proposals/{self.project_id}/rounds',
                               json={'mode': 'practice', 'judge_keys': ['J2'], 'personas': {'J2': {'role': '업계 전문가'}}})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        state = rounds.get_round(body['round_id'], self.owner)['state']
        self.assertEqual({q['asker'] for q in state['questions']}, {'J2'})
        self.assertEqual(body['mode_info']['practice']['judge_keys'], ['J2'])
        rows = round_reports.dashboard(self.project_id, self.owner)['rounds']
        row = next(r for r in rows if r['round_id'] == body['round_id'])
        self.assertEqual((row['mode'], row['judge_count']), ('practice', 1))

    def test_custom_round_wording_tts_and_unchanged_judgment_input(self):
        personas = {key: {'attitude': 'hostile', 'gender': 'female', 'seniority': '임원'} for key in JUDGE_KEYS}
        res = self.client.post(f'/api/proposals/{self.project_id}/rounds', json={'mode': 'custom', 'personas': personas})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        rid, turn = body['round_id'], body['turn']
        state = rounds.get_round(rid, self.owner)['state']
        original = next(t for t in state['turns'] if t['id'] == turn['turn_id'])['text']
        self.assertNotEqual(turn['text'], original)
        self.assertTrue(turn['text'].endswith(original))
        # first question audio was synthesized with the persona voice and hostile tone
        first = next(call for call in self.tts_calls if call[0] == turn['text'])
        voice, instructions = first[2]
        self.assertIn(voice, modes.FEMALE_VOICES)
        self.assertIn('skeptical', instructions)
        self.assertEqual(body['mode_info']['personas'][0]['label'], '임원 · 비우호 · 여성')
        # judgment sees the original question, so scores stay comparable with 실전 rounds
        answer = self.client.post(f'/api/rounds/{rid}/answer', data={'turn_id': turn['turn_id'],
                                                                     'transcript': '망분리는 내부 GPU로 처리합니다.', 'duration_sec': '5'})
        self.assertEqual(answer.status_code, 200, answer.text)
        rounds.wait_background(rid, timeout=10)
        judged = [payload for name, _, payload in FakeGateway.requests if name == 'ptssam_answer_judgment']
        self.assertTrue(judged)
        self.assertEqual(judged[0]['question_text'], original)

    def test_custom_report_lists_persona_settings(self):
        FakeGateway.scores, FakeGateway.audit_status = {}, 'PASS'
        res = self.client.post(f'/api/proposals/{self.project_id}/rounds',
                               json={'mode': 'custom', 'personas': {'J2': {'department': '품질', 'attitude': 'friendly'}}})
        rid, turn = res.json()['round_id'], res.json()['turn']
        self.client.post(f'/api/rounds/{rid}/answer', data={'turn_id': turn['turn_id'], 'transcript': '내부 GPU로 처리합니다.', 'duration_sec': '4'})
        rounds.wait_background(rid, timeout=10)
        self.assertEqual(self.client.post(f'/api/rounds/{rid}/end', json={'reason': 'user'}).status_code, 200)
        report = self.client.get(f'/api/rounds/{rid}/report')
        self.assertEqual(report.status_code, 200, report.text)
        info = report.json()['mode_info']
        self.assertEqual(info['mode'], 'custom')
        j2 = next(p for p in info['personas'] if p['judge_key'] == 'J2')
        self.assertEqual((j2['customized'], j2['label']), (True, '품질 부서 · 우호'))
        self.assertFalse(next(p for p in info['personas'] if p['judge_key'] == 'J1')['customized'])

    def test_invalid_persona_is_422(self):
        res = self.client.post(f'/api/proposals/{self.project_id}/rounds',
                               json={'mode': 'custom', 'personas': {'J1': {'attitude': 'rude'}}})
        self.assertEqual(res.status_code, 422)


if __name__ == '__main__':
    unittest.main()
