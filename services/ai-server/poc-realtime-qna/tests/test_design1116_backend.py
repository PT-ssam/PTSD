"""11.16 design backend: 일정 CRUD, 심사위원 구성 저장, 분야별 심사위원 집계, 누적 보고서, 계정 정보,
우호도별 꼬리 질문 상한. Temp DB, fake AI only (no network, no paid calls)."""
import json
import os
import tempfile
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import account, judge_panels, lab_store, modes, round_aggregates, round_reports, rounds, schedules
from src.ai_eval.lab_auth import auth_middleware, router as auth_router
import tests.test_modes as TM
from tests.test_rounds import FakeGateway, FakeProvider, make_analysis

PASSWORD = 'correct horse battery 42'


def _app() -> TestClient:
    app = FastAPI()
    app.middleware('http')(auth_middleware)
    for router in (auth_router, schedules.router, judge_panels.router, account.router, round_aggregates.router,
                   round_reports.router):
        app.include_router(router)
    return TestClient(app)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3'})
        self.env.start()
        self.client = _app()
        self.other = _app()
        self.owner = self.register(self.client, 'a@example.com')
        self.other_owner = self.register(self.other, 'b@example.com')

    def tearDown(self):
        self.client.close()
        self.other.close()
        self.env.stop()
        self.tmp.cleanup()

    @staticmethod
    def register(client, email):
        res = client.post('/api/auth/register', json={'email': email, 'password': PASSWORD})
        assert res.status_code == 200, res.text
        return res.json()['user']['id']

    def proposal(self, owner, title='제안 A', date=None, analysis=None):
        project_id = str(uuid.uuid4())
        with lab_store._connect() as db:
            db.execute('INSERT INTO lab_projects(id,title,owner_id,status,presentation_date,analysis_json) VALUES(?,?,?,?,?,?)',
                       (project_id, title, owner, 'READY', date, json.dumps(analysis or make_analysis(), ensure_ascii=False)))
        return project_id


class ScheduleTest(_Base):
    def test_crud_validation_and_isolation(self):
        pid = self.proposal(self.owner, '제안 A', '2026-12-01')
        res = self.client.post('/api/schedules', json={'title': '리허설', 'start_date': '2026-11-20', 'start_time': '10:00',
                                                       'end_time': '11:30', 'project_id': pid, 'memo': '회의실 3'})
        self.assertEqual(res.status_code, 201, res.text)
        event = res.json()
        self.assertEqual((event['end_date'], event['all_day'], event['project_title'], event['memo']),
                         ('2026-11-20', False, '제안 A', '회의실 3'))
        allday = self.client.post('/api/schedules', json={'title': '워크숍', 'start_date': '2026-11-25',
                                                          'end_date': '2026-11-27', 'all_day': True, 'start_time': '09:00'}).json()
        self.assertIsNone(allday['start_time'])          # all-day ignores times
        listed = self.client.get('/api/schedules', params={'start': '2026-11-26', 'end': '2026-12-31'}).json()
        self.assertEqual([e['title'] for e in listed['events']], ['워크숍'])   # overlapping range only
        self.assertEqual(listed['presentations'], [{'project_id': pid, 'title': '제안 A', 'date': '2026-12-01'}])
        # update (partial, re-validated) and delete
        upd = self.client.patch(f"/api/schedules/{event['id']}", json={'title': '최종 리허설', 'end_time': None})
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertEqual((upd.json()['title'], upd.json()['end_time'], upd.json()['start_time']), ('최종 리허설', None, '10:00'))
        self.assertEqual(self.client.patch(f"/api/schedules/{event['id']}", json={'start_time': '25:00'}).status_code, 422)
        # another user can neither see, change nor delete it, nor link to my proposal
        self.assertEqual(self.other.get('/api/schedules').json(), {'events': [], 'presentations': [], 'categories': []})
        self.assertEqual(self.other.patch(f"/api/schedules/{event['id']}", json={'title': 'x'}).status_code, 404)
        self.assertEqual(self.other.delete(f"/api/schedules/{event['id']}").status_code, 404)
        self.assertEqual(self.other.post('/api/schedules', json={'title': 'x', 'start_date': '2026-11-20', 'all_day': True,
                                                                 'project_id': pid}).status_code, 422)
        self.assertEqual(self.client.delete(f"/api/schedules/{event['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/schedules/{event['id']}").status_code, 404)
        self.assertEqual(self.client.get('/api/schedules').status_code, 200)

    def test_validation_errors(self):
        bad = [{'title': '', 'start_date': '2026-11-20', 'all_day': True},
               {'title': 'x' * 41, 'start_date': '2026-11-20', 'all_day': True},
               {'title': 'a', 'start_date': '2026-02-30', 'all_day': True},
               {'title': 'a', 'start_date': '2026-11-20', 'end_date': '2026-11-19', 'all_day': True},
               {'title': 'a', 'start_date': '2026-11-20'},                                     # timed needs a start
               {'title': 'a', 'start_date': '2026-11-20', 'start_time': '11:00', 'end_time': '10:00'},
               {'title': 'a', 'start_date': '2026-11-20', 'all_day': True, 'memo': 'm' * 501}]
        for body in bad:
            self.assertEqual(self.client.post('/api/schedules', json=body).status_code, 422, body)
        self.assertEqual(self.client.post('/api/schedules', json={'title': 'a', 'start_date': '2026-11-20',
                                                                  'all_day': True, 'color': 'red'}).status_code, 422)

    def test_upcoming_merges_presentations_and_events(self):
        pid = self.proposal(self.owner, '제안 A', '2026-11-18')
        self.proposal(self.owner, '지난 제안', '2026-11-01')
        self.client.post('/api/schedules', json={'title': '진행 중', 'start_date': '2026-11-10', 'end_date': '2026-11-17', 'all_day': True})
        self.client.post('/api/schedules', json={'title': '같은 날', 'start_date': '2026-11-18', 'start_time': '09:00', 'project_id': pid})
        self.client.post('/api/schedules', json={'title': '끝남', 'start_date': '2026-11-01', 'all_day': True})
        body = self.client.get('/api/schedules/upcoming', params={'today': '2026-11-16', 'limit': 5}).json()
        self.assertEqual([(i['kind'], i['title'], i['date']) for i in body['items']],
                         [('event', '진행 중', '2026-11-16'), ('presentation', '제안 A 발표', '2026-11-18'),
                          ('event', '같은 날', '2026-11-18')])
        self.assertEqual(body['items'][2]['project_title'], '제안 A')
        # a deleted proposal: its presentation disappears and the event link is dropped
        lab_store.soft_delete_proposal(pid, self.owner)
        body = self.client.get('/api/schedules/upcoming', params={'today': '2026-11-16'}).json()
        self.assertEqual([i['title'] for i in body['items']], ['진행 중', '같은 날'])
        self.assertIsNone(body['items'][1]['project_id'])
        self.assertEqual(self.client.get('/api/schedules/upcoming', params={'today': '16-11-2026'}).status_code, 422)


class JudgePanelTest(_Base):
    PANEL = [{'key': 'J1', 'role': '대학 교수', 'stance': 'hostile', 'face': '기술'},
             {'key': 'J2', 'role': '', 'stance': 'friendly', 'face': '보안'}]

    def test_prep_consume_history_and_isolation(self):
        pid = self.proposal(self.owner)
        self.assertEqual(self.client.get(f'/api/proposals/{pid}/judge-panels').json(), {'prep': None, 'history': []})
        saved = self.client.put(f'/api/proposals/{pid}/judge-panels/prep', json={'panel': self.PANEL})
        self.assertEqual(saved.status_code, 200, saved.text)
        again = self.client.put(f'/api/proposals/{pid}/judge-panels/prep', json={'panel': self.PANEL[:1]})
        self.assertEqual(again.json()['panel'], self.PANEL[:1])                 # one current composition, replaced
        all_panels = self.client.get('/api/judge-panels').json()['panels']
        self.assertEqual(all_panels[pid]['prep']['panel'], self.PANEL[:1])
        # starting a round moves the used panel into the history and clears the current one
        res = self.client.post(f'/api/proposals/{pid}/judge-panels/consume', json={'mode': 'practice', 'source': '연습 1회차',
                                                                                    'panel': self.PANEL})
        self.assertEqual(res.status_code, 200, res.text)
        slot = self.client.get(f'/api/proposals/{pid}/judge-panels').json()
        self.assertIsNone(slot['prep'])
        self.assertEqual([(h['mode'], h['from'], h['panel']) for h in slot['history']], [('practice', '연습 1회차', self.PANEL)])
        entry = slot['history'][0]['id']
        self.assertEqual(self.client.patch(f'/api/judge-panels/history/{entry}', json={'name': '공격형'}).json()['name'], '공격형')
        self.assertEqual(self.client.patch(f'/api/judge-panels/history/{entry}', json={'name': 'n' * 21}).status_code, 422)
        # the other user sees nothing and cannot touch it
        self.assertEqual(self.other.get('/api/judge-panels').json(), {'panels': {}})
        self.assertEqual(self.other.get(f'/api/proposals/{pid}/judge-panels').status_code, 404)
        self.assertEqual(self.other.put(f'/api/proposals/{pid}/judge-panels/prep', json={'panel': self.PANEL}).status_code, 404)
        self.assertEqual(self.other.patch(f'/api/judge-panels/history/{entry}', json={'name': 'x'}).status_code, 404)
        self.assertEqual(self.other.delete(f'/api/judge-panels/history/{entry}').status_code, 404)
        self.assertEqual(self.client.delete(f'/api/judge-panels/history/{entry}').status_code, 200)
        self.assertEqual(self.client.get(f'/api/proposals/{pid}/judge-panels').json()['history'], [])

    def test_validation_history_cap_and_deleted_proposal(self):
        pid = self.proposal(self.owner)
        for bad in ([], [{'key': 'J1', 'stance': 'angry'}], [{'key': 'J1', 'role': '회장'}],
                    [{'key': 'J 1'}], [{'key': 'J1'}, {'key': 'J1'}]):
            self.assertEqual(self.client.put(f'/api/proposals/{pid}/judge-panels/prep', json={'panel': bad}).status_code, 422, bad)
        self.assertEqual(self.client.post(f'/api/proposals/{pid}/judge-panels/consume', json={'mode': 'arcade'}).status_code, 422)
        for n in range(judge_panels.HISTORY_LIMIT + 3):
            self.client.post(f'/api/proposals/{pid}/judge-panels/consume', json={'mode': 'real', 'source': f'실전 {n + 1}회차',
                                                                                  'panel': self.PANEL})
        history = self.client.get(f'/api/proposals/{pid}/judge-panels').json()['history']
        self.assertEqual(len(history), judge_panels.HISTORY_LIMIT)
        # consume without a current composition and without a panel adds nothing
        self.client.post(f'/api/proposals/{pid}/judge-panels/consume', json={'mode': 'real'})
        self.assertEqual(len(self.client.get(f'/api/proposals/{pid}/judge-panels').json()['history']), judge_panels.HISTORY_LIMIT)
        lab_store.soft_delete_proposal(pid, self.owner)
        self.assertEqual(self.client.get('/api/judge-panels').json(), {'panels': {}})

    def test_import_local_storage_once(self):
        pid = self.proposal(self.owner)
        foreign = self.proposal(self.other_owner)
        blob = {pid: {'prep': {'at': 1763000000000, 'panel': self.PANEL},
                      'history': [{'id': 'h1', 'at': 1762000000000, 'mode': 'real', 'from': '실전 1회차', 'name': '기본', 'panel': self.PANEL},
                                  {'id': 'h2', 'at': 1761000000000, 'mode': 'bogus', 'panel': self.PANEL}]},
                foreign: {'prep': {'at': 1, 'panel': self.PANEL}, 'history': []},
                'missing': {'prep': None, 'history': []}}
        res = self.client.post('/api/judge-panels/import', json={'data': blob})
        self.assertEqual(res.json(), {'imported': 2, 'skipped': 2})
        slot = self.client.get(f'/api/proposals/{pid}/judge-panels').json()
        self.assertEqual(slot['prep'], {'at': 1763000000000, 'panel': self.PANEL})
        self.assertEqual([(h['name'], h['at']) for h in slot['history']], [('기본', 1762000000000)])
        # a second import (another browser / retry) never duplicates or overwrites
        self.assertEqual(self.client.post('/api/judge-panels/import', json={'data': blob}).json()['imported'], 0)
        self.assertEqual(len(self.client.get(f'/api/proposals/{pid}/judge-panels').json()['history']), 1)
        self.assertEqual(self.other.get(f'/api/proposals/{foreign}/judge-panels').json(), {'prep': None, 'history': []})


class AccountTest(_Base):
    def test_profile_and_password_change(self):
        me = self.client.get('/api/account').json()['account']
        self.assertEqual((me['email'], me['role'], me['name'], me['dept'], me['title']), ('a@example.com', 'USER', None, None, None))
        self.assertNotIn('password_hash', me)
        res = self.client.patch('/api/account', json={'name': ' 홍길동 ', 'dept': '제안팀', 'title': 'PM'})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual({k: res.json()['account'][k] for k in ('name', 'dept', 'title')}, {'name': '홍길동', 'dept': '제안팀', 'title': 'PM'})
        for bad in ({'name': ''}, {'title': '회장'}, {'dept': 'd' * 41}, {'role': 'ADMIN'}, {'email': 'x@example.com'}):
            self.assertEqual(self.client.patch('/api/account', json=bad).status_code, 422, bad)
        self.assertEqual(self.client.get('/api/account').json()['account']['role'], 'USER')
        self.assertEqual(self.other.get('/api/account').json()['account']['name'], None)   # per user
        # password change: current password checked, app rule applied, other sessions ended, this one kept
        second = _app()
        self.assertEqual(second.post('/api/auth/login', json={'email': 'a@example.com', 'password': PASSWORD}).status_code, 200)
        self.assertEqual(self.client.post('/api/account/password', json={'current_password': 'wrong password 1', 'new_password': 'new password 12345'}).status_code, 403)
        self.assertEqual(self.client.post('/api/account/password', json={'current_password': PASSWORD, 'new_password': 'short1'}).status_code, 422)
        self.assertEqual(self.client.post('/api/account/password', json={'current_password': PASSWORD, 'new_password': 'onlyletterslong'}).status_code, 422)
        self.assertEqual(self.client.post('/api/account/password', json={'current_password': PASSWORD, 'new_password': PASSWORD}).status_code, 422)
        ok = self.client.post('/api/account/password', json={'current_password': PASSWORD, 'new_password': 'new password 12345'})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.client.get('/api/account').status_code, 200)             # current session kept
        self.assertEqual(second.get('/api/account').status_code, 401)                  # other session ended
        second.close()
        fresh = _app()
        self.assertEqual(fresh.post('/api/auth/login', json={'email': 'a@example.com', 'password': PASSWORD}).status_code, 401)
        self.assertEqual(fresh.post('/api/auth/login', json={'email': 'a@example.com', 'password': 'new password 12345'}).status_code, 200)
        fresh.close()

    def test_wrong_current_password_is_rate_limited(self):
        for _ in range(account.MAX_WRONG_CURRENT):
            self.assertEqual(self.client.post('/api/account/password', json={'current_password': 'nope nope 123', 'new_password': 'new password 12345'}).status_code, 403)
        self.assertEqual(self.client.post('/api/account/password', json={'current_password': PASSWORD, 'new_password': 'new password 12345'}).status_code, 429)

    def test_requires_login(self):
        anon = _app()
        self.assertEqual(anon.get('/api/account').status_code, 401)
        self.assertEqual(anon.get('/api/schedules').status_code, 401)
        self.assertEqual(anon.get('/api/judge-panels').status_code, 401)
        anon.close()


def _question(qid, judge, scores, followups=0, item='I1'):
    return {'question_id': qid, 'no': 1, 'title': qid, 'judge_key': judge, 'item_key': item, 'followup_count': followups,
            'thread': [{'kind': 'QUESTION', 'text': f'{qid} 질문'}], 'avg': dict(zip(round_reports.INDICATORS, scores))}


def _report(round_no, questions, indicators, table):
    return {'scale': 10, 'round_no': round_no, 'questions': questions,
            'indicators': {ind: {'avg': v, 'delta': None} for ind, v in zip(round_reports.INDICATORS, indicators)},
            'item_table': table}


def _row(key, name, points, judge, scores, count=1):
    return {'item_key': key, 'name': name, 'points': points, 'judge_name': judge, 'question_count': count,
            **dict(zip(round_reports.INDICATORS, scores))}


class AggregateTest(_Base):
    """Rounds and reports written directly (no AI): 연습 2회(custom, practice 일부 위원) + 실전 1회."""

    def setUp(self):
        super().setUp()
        self.pid = self.proposal(self.owner, '집계 제안', '2026-11-30')
        judges = make_analysis()['judges']
        self.add_round(1, 'custom', {'J1': {'attitude': 'hostile', 'role': '대학 교수'}, 'J2': {'attitude': 'friendly'}}, judges,
                       turns=[('J1', 'complete'), ('J1', 'incomplete'), ('J2', 'complete')],
                       report=_report(1, [_question('a', 'J1', [4, 5, 6, 5], followups=2), _question('b', 'J2', [8, 8, 8, 8])],
                                      [6, 6, 7, 6], [_row('I1', '정보보호', 20, 'J2 위원', [6, 6, 7, 6], 2),
                                                     _row('I2', '데이터 아키텍처', 30, 'J3 위원', [5, 4, 6, 6])]))
        self.add_round(2, 'real', {'J1': {'attitude': 'neutral'}}, judges, turns=[('J1', 'complete')],
                       report=_report(2, [_question('c', 'J1', [9, 9, 9, 9])], [9, 9, 9, 9],
                                      [_row('I1', '정보보호', 20, 'J2 위원', [9, 9, 9, 9])]))
        self.add_round(3, 'practice', {'J1': {'attitude': 'hostile', 'role': '업계 전문가'}}, judges, turns=[('J1', 'incomplete')],
                       practice={'judge_keys': ['J1'], 'section_name': 'J1 위원', 'kind': 'voice'},
                       report=_report(3, [_question('a', 'J1', [5, 5, 5, 4], followups=1)], [7, 8, 7, 8],
                                      [_row('I1', '정보보호', 20, 'J2 위원', [7, 8, 7, 8]),
                                       _row('I2', '데이터 아키텍처', 30, 'J3 위원', [6, 5, 7, 7])]))
        self.add_round(4, 'custom', {}, judges, status='IN_PROGRESS')

    def add_round(self, no, mode, personas, judges, turns=(), report=None, practice=None, status='REPORTED'):
        rid = str(uuid.uuid4())
        state = {'kind': 'round', 'round_id': rid, 'project_id': self.pid, 'round_no': no, 'status': status, 'mode': mode,
                 'started_at': f'2026-11-1{no}T09:00:00+00:00', 'duration_sec': 600 + no, 'judges': judges,
                 'persona_settings': personas,
                 'turns': [{'id': f't{i}', 'kind': 'QUESTION', 'judge_key': j, 'judgment_status': 'done',
                            'judgment': {'status': s}} for i, (j, s) in enumerate(turns)]}
        if practice:
            state['practice'] = practice
        rounds._insert_round(rid, self.pid, self.owner, state)
        if report:
            rounds.save_report(rid, report)
        return rid

    def test_judge_stats_by_mode(self):
        body = self.client.get(f'/api/proposals/{self.pid}/dashboard/judges').json()
        practice = {j['judge_key']: j for j in body['judge_stats']['practice']}
        j1 = practice['J1']
        self.assertEqual((j1['rounds'], j1['questions'], j1['followups']), (2, 2, 3))
        self.assertEqual(j1['attitudes'], {'friendly': 0, 'neutral': 0, 'hostile': 2})
        self.assertEqual(j1['roles'], [{'role': '대학 교수', 'count': 1}, {'role': '업계 전문가', 'count': 1}])
        self.assertEqual(j1['avg_score'], 4.9)                       # (5.0 + 4.75) / 2 = 4.875 → 4.9
        self.assertEqual(j1['indicators']['accuracy'], 4.5)
        self.assertEqual((j1['judged'], j1['complete'], j1['complete_rate']), (3, 1, 0.33))
        j2 = practice['J2']
        self.assertEqual((j2['rounds'], j2['questions'], j2['avg_score'], j2['attitudes']['friendly']), (1, 1, 8.0, 1))
        j3 = practice['J3']                                           # seated in round 1 only, asked nothing
        self.assertEqual((j3['rounds'], j3['questions'], j3['avg_score'], j3['attitudes']['neutral']), (1, 0, None, 1))
        real = {j['judge_key']: j for j in body['judge_stats']['real']}
        self.assertEqual((real['J1']['questions'], real['J1']['attitudes']['neutral'], real['J1']['avg_score']), (1, 1, 9.0))
        self.assertEqual(real['J5']['rounds'], 1)
        only = self.client.get(f'/api/proposals/{self.pid}/dashboard/judges', params={'mode': 'real'}).json()['judge_stats']
        self.assertEqual(list(only), ['real'])
        self.assertEqual(self.client.get(f'/api/proposals/{self.pid}/dashboard/judges', params={'mode': 'x'}).status_code, 422)
        self.assertEqual(self.other.get(f'/api/proposals/{self.pid}/dashboard/judges').status_code, 404)
        self.assertNotIn('judge_stats', self.client.get(f'/api/proposals/{self.pid}/dashboard').json())   # contract unchanged

    # 누적 보고서(11.18 시안으로 바뀜)는 tests/test_design1118_backend.py 에서 확인한다.


class FollowupPolicyTest(unittest.TestCase):
    def state(self, attitude, existing=0):
        root = {'id': 'q1', 'asker': 'J1', 'origin': 'POOL'}
        questions = [root] + [{'id': f'd{n}', 'asker': 'J1', 'origin': 'DYNAMIC', 'parent_question_id': 'q1'}
                              for n in range(existing)]
        state = {'mode': 'custom', 'questions': questions, 'persona_settings': {'J1': {'attitude': attitude}} if attitude else {}}
        return state, root

    def test_budget_by_attitude(self):
        budgets = {att: modes.followup_budget(*self.state(att), 'q1') for att in ('friendly', 'neutral', 'hostile')}
        self.assertEqual(budgets, {'friendly': 1, 'neutral': 2, 'hostile': 3})
        self.assertLess(budgets['friendly'], budgets['neutral'])
        self.assertLess(budgets['neutral'], budgets['hostile'])
        # per-thread totals: friendly stops after 1, neutral after 2, hostile after 4
        self.assertEqual(modes.followup_budget(*self.state('friendly', 1), 'q1'), 0)
        self.assertEqual(modes.followup_budget(*self.state('neutral', 1), 'q1'), 1)
        self.assertEqual(modes.followup_budget(*self.state('hostile', 3), 'q1'), 1)
        self.assertEqual(modes.followup_budget(*self.state('hostile', 4), 'q1'), 0)

    def test_rounds_without_attitude_keep_old_behaviour(self):
        state, root = self.state(None, existing=7)
        self.assertEqual(modes.followup_budget(state, root, 'q1'), rounds.MAX_DYNAMIC_FOLLOWUPS)
        plain = {'mode': 'real', 'questions': [root]}                 # 실전 without 심사위원 설정
        self.assertEqual(modes.followup_policy(plain, 'J1'), modes.DEFAULT_FOLLOWUP_POLICY)


class FollowupPolicyRoundTest(unittest.TestCase):
    """Through the real judge graph with the fake gateway: an incomplete answer gets 1 follow-up from a friendly
    judge, 3 from a hostile one (the fake model always proposes 4)."""
    setUp = TM.ModeRoundApiTest.setUp
    tearDown = TM.ModeRoundApiTest.tearDown
    fake_tts = TM.ModeRoundApiTest.fake_tts

    def followups_after_incomplete(self, attitude):
        previous = FakeGateway.dynamic_count
        self.addCleanup(setattr, FakeGateway, 'dynamic_count', previous)
        FakeGateway.dynamic_count = 4
        FakeGateway.judgment_statuses = ['incomplete']
        personas = {key: {'attitude': attitude} for key in TM.JUDGE_KEYS}
        res = self.client.post(f'/api/proposals/{self.project_id}/rounds', json={'mode': 'custom', 'personas': personas})
        self.assertEqual(res.status_code, 200, res.text)
        rid, turn = res.json()['round_id'], res.json()['turn']
        answer = self.client.post(f'/api/rounds/{rid}/answer', data={'turn_id': turn['turn_id'], 'transcript': '잘 모르겠습니다.',
                                                                     'duration_sec': '3'})
        self.assertEqual(answer.status_code, 200, answer.text)
        rounds.wait_background(rid, timeout=10)
        state = rounds.get_round(rid, self.owner)['state']
        return [q for q in state['questions'] if q.get('origin') == 'DYNAMIC']

    def test_friendly_asks_fewer_followups(self):
        self.assertEqual(len(self.followups_after_incomplete('friendly')), 1)

    def test_hostile_asks_more_followups(self):
        self.assertEqual(len(self.followups_after_incomplete('hostile')), 3)

    def test_no_generation_call_when_budget_is_used_up(self):
        state = {'mode': 'custom', 'persona_settings': {'J1': {'attitude': 'friendly'}},
                 'questions': [{'id': 'q1', 'asker': 'J1'}, {'id': 'd1', 'origin': 'DYNAMIC', 'parent_question_id': 'q1'}]}
        with patch.object(rounds, '_turn_context', lambda *a: (state, {}, state['questions'][0], '답변')), \
                patch.object(rounds, '_generate_dynamic', side_effect=AssertionError('must not call the model')):
            self.assertEqual(rounds.judge_step_followups('rid', None, 't1', {'missing_points': ['x']}), 0)


if __name__ == '__main__':
    unittest.main()
