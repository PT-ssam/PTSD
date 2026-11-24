"""P-07 평가 작업(/internal/evaluation-jobs) — fakes only (no network, no paid calls)."""
from __future__ import annotations

import os
import threading
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import be_contract, be_registry, evaluation_jobs as E, rounds
from tests import test_agent_pipeline as AP
from tests import test_rounds as T

BE_SESSION = '123'


def job_body(job_id='c3d2a1b0-0000-4000-8000-000000000001', attempt=1, session=BE_SESSION, **extra):
    return {'jobId': job_id, 'attemptNo': attempt, 'sessionId': session, 'projectId': '42', 'mode': 'REAL',
            'personaSetId': '7', 'participantPersonaIds': ['311', '312', '313', '314', '315'],
            'endedAt': '2026-11-27T05:20:00Z', **extra}


class _Base(unittest.TestCase):
    setUp_base = T.RoundApiTest.setUp
    tearDown_base = T.RoundApiTest.tearDown
    fake_tts = T.RoundApiTest.fake_tts
    settle = T.RoundApiTest.settle
    make_project = T.RoundApiTest.make_project
    start = T.RoundApiTest.start
    answer = T.RoundApiTest.answer

    def setUp(self):
        self.setUp_base()
        self.posted: list[tuple[str, dict, dict]] = []
        self.post_code = 204
        self.spawned: list[tuple[str, int]] = []
        self.sync = True

        def poster(url, body, headers):
            self.posted.append((url, body, headers))
            return self.post_code

        def spawn(job_id, attempt):
            self.spawned.append((job_id, attempt))
            if self.sync:
                E.run_job(job_id, attempt)

        for p in (patch.object(E, 'poster', poster), patch.object(E, '_spawn', spawn),
                  patch.object(E, 'sleep', lambda s: None),
                  patch.dict(os.environ, {'PTSSAM_BE_BASE_URL': 'http://be.test', 'PTSSAM_BE_CALLBACK_TOKEN': 'cb',
                                          'PTSSAM_INTERNAL_TOKEN': '', 'PTSSAM_EVAL_POLL_SEC': '0.01'})):
            p.start()
            self.patches.append(p)
        app = FastAPI()
        app.include_router(E.router)
        self.c = TestClient(app)

    def tearDown(self):
        self.c.close()
        self.tearDown_base()

    def link(self, rid):
        be_registry.link_session(BE_SESSION, rid, self.project_id, 'REAL')
        be_registry.link_project('42', self.project_id, {'101': 'file-rfp'})
        for pid, judge in zip(('311', '312', '313', '314', '315'), ('J5', 'J2', 'J3', 'J4', 'J1')):
            be_registry.link_persona(pid, self.project_id, judge)

    def play(self, n=3):
        started = self.start()
        rid, turn = started['round_id'], started['turn']
        for _ in range(n):
            body = self.answer(rid, turn['turn_id'])
            self.settle()
            turn = body['turn']
            if turn is None:
                break
        self.link(rid)
        return rid

    def result_body(self):
        self.assertTrue(self.posted, 'no callback was sent')
        url, body, headers = self.posted[-1]
        self.assertEqual(url, 'http://be.test/api/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001/result')
        self.assertEqual(headers, {'Authorization': 'Bearer cb'})
        return body


class EvaluationJobTest(_Base):
    def test_success_grades_follow_judgments_and_pass_contract(self):
        T.FakeGateway.dynamic_count = 0
        T.FakeGateway.status_by_question = {'q1': 'complete', 'q2': 'unclassified', 'q3': 'incomplete',
                                            'q4': 'unclassified', 'q5': 'incomplete'}
        rid = self.play(3)
        response = self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()['status'], 'QUEUED')
        result = self.result_body()
        self.assertEqual(be_contract.validate('evaluationJobResult', result), [])
        self.assertEqual((result['status'], result['reportVersion']), ('SUCCEEDED', 'ptssam.report/v1'))
        state = rounds.get_round(rid, None)['state']
        by_qid = {t['question_id']: t['judgment'] for t in state['turns'] if t.get('judgment')}
        expected = {'complete': 'BLUE', 'unclassified': 'YELLOW', 'incomplete': 'RED'}
        report = result['report']
        self.assertEqual(len(report['questions']), len(by_qid))
        grades = set()
        for q in report['questions']:
            qid = next(k for k in by_qid if be_contract.question_ref({'id': k}) == q['questionRef'])
            self.assertEqual(q['grade'], expected[by_qid[qid]['status']], qid)
            grades.add(q['grade'])
            self.assertIn(q['askedByPersonaId'], (311, 312, 313, 314, 315))
            self.assertTrue(q['turns'] and q['turns'][0]['kind'] == 'MAIN')
            self.assertIn('ACCURACY', q['scores'])
        self.assertEqual(grades, {'BLUE', 'YELLOW', 'RED'})
        self.assertEqual(report['sessionId'], BE_SESSION)
        self.assertEqual(set(report['summary']), {'ACCURACY', 'LOGIC', 'PERSUASIVENESS', 'ATTITUDE'})
        status = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001?attemptNo=1').json()
        self.assertEqual(status['status'], 'SUCCEEDED')
        self.assertEqual(status['progress']['done'], status['progress']['total'])
        self.assertEqual(status['report']['questions'], report['questions'])
        self.assertIsNotNone(status['heartbeatAt'])
        self.assertEqual(E._get('c3d2a1b0-0000-4000-8000-000000000001')['callback_status'], 'DELIVERED')

    def test_idempotency_rules(self):
        self.sync = False
        self.assertEqual(self.c.post('/internal/evaluation-jobs', json=job_body()).status_code, 202)
        again = self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual((again.status_code, again.json()['status']), (202, 'QUEUED'))
        self.assertEqual(len(self.spawned), 1)                                    # same body: no re-run
        conflict = self.c.post('/internal/evaluation-jobs', json=job_body(mode='PRACTICE'))
        self.assertEqual((conflict.status_code, conflict.json()['error']['code']), (409, 'JOB_ID_CONFLICT'))
        newer = self.c.post('/internal/evaluation-jobs', json=job_body(attempt=2, mode='PRACTICE'))
        self.assertEqual(newer.status_code, 202)
        self.assertEqual(self.spawned[-1][1], 2)
        self.assertEqual(self.c.post('/internal/evaluation-jobs', json=job_body(attempt=1)).status_code, 409)
        bad = self.c.post('/internal/evaluation-jobs', json={'jobId': 'x'})
        self.assertEqual((bad.status_code, bad.json()['error']['code']), (422, 'INVALID_REQUEST'))
        self.assertEqual(self.c.post('/internal/evaluation-jobs', content=b'nope').status_code, 422)
        # the superseded attempt 1 never writes or calls back
        self.assertIsNone(E.run_job('c3d2a1b0-0000-4000-8000-000000000001', 1))
        self.assertEqual(self.posted, [])
        missing = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001?attemptNo=1')
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(self.c.get('/internal/evaluation-jobs/none').status_code, 404)

    def test_session_not_linked_fails(self):
        self.c.post('/internal/evaluation-jobs', json=job_body(session='999'))
        result = self.result_body()
        self.assertEqual((result['status'], result['errorCode']), ('FAILED', 'SESSION_RECORD_NOT_FOUND'))
        self.assertEqual(be_contract.validate('evaluationJobResult', result), [])

    def test_round_without_answers_fails(self):
        started = self.start()
        self.link(started['round_id'])
        self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual(self.result_body()['errorCode'], 'SESSION_RECORD_NOT_FOUND')

    def test_auth(self):
        with patch.dict(os.environ, {'PTSSAM_INTERNAL_TOKEN': 'secret'}):
            self.assertEqual(self.c.post('/internal/evaluation-jobs', json=job_body()).status_code, 401)
            self.assertEqual(self.c.get('/internal/evaluation-jobs/x').status_code, 401)
            self.sync = False
            ok = self.c.post('/internal/evaluation-jobs', json=job_body(), headers={'Authorization': 'Bearer secret'})
            self.assertEqual(ok.status_code, 202)

    def test_late_result_409_is_dropped_and_5xx_retried(self):
        self.post_code = 409
        self.c.post('/internal/evaluation-jobs', json=job_body(session='999'))
        self.assertEqual(len(self.posted), 1)
        self.assertEqual(E._get('c3d2a1b0-0000-4000-8000-000000000001')['callback_status'], 'DROPPED_409')
        self.posted.clear()
        self.post_code = 503
        self.c.post('/internal/evaluation-jobs', json=job_body(attempt=2, session='999'))
        self.assertEqual(len(self.posted), 4)                                       # 1 + 3 retries
        self.assertEqual(E._get('c3d2a1b0-0000-4000-8000-000000000001')['callback_status'], 'FAILED_503')

    def test_heartbeat_and_progress_while_running(self):
        T.FakeGateway.dynamic_count = 0
        rid = self.play(2)
        gate = threading.Event()
        real = E._round_report

        def slow(round_id, deadline, progress):
            progress(0, 2)
            gate.wait(5)
            return real(round_id, deadline, progress)

        self.sync = False
        with patch.dict(os.environ, {'PTSSAM_EVAL_HEARTBEAT_SEC': '0.05'}), patch.object(E, '_round_report', slow):
            self.c.post('/internal/evaluation-jobs', json=job_body())
            worker = threading.Thread(target=E.run_job, args=self.spawned[-1])
            worker.start()
            time.sleep(0.3)
            running = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001').json()
            self.assertEqual(running['status'], 'RUNNING')
            self.assertEqual(running['progress'], {'done': 0, 'total': 2})
            self.assertNotIn('report', running)
            first = running['heartbeatAt']
            time.sleep(1.1)
            later = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001').json()['heartbeatAt']
            self.assertGreater(later, first)
            gate.set()
            worker.join(10)
        self.assertEqual(self.result_body()['status'], 'SUCCEEDED')
        self.assertEqual(rounds.get_round(rid, None)['state']['status'], 'REPORTED')

    def test_timeout(self):
        T.FakeGateway.dynamic_count = 0
        self.play(1)

        def never(round_id, deadline, progress):
            raise E._Failed('TIMEOUT')
        with patch.object(E, '_round_report', never):
            self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual(self.result_body()['errorCode'], 'TIMEOUT')

    def test_self_evaluate(self):
        T.FakeGateway.dynamic_count = 0
        self.play(2)
        with patch.dict(os.environ, {'PTSSAM_EVAL_SELF_START': 'on'}):
            self.assertTrue(E.self_start_enabled())
        job_id = E.self_evaluate(BE_SESSION)
        self.assertIsNotNone(job_id)
        url, body, _ = self.posted[-1]
        self.assertTrue(url.endswith(f'/api/internal/evaluation-jobs/{job_id}/result'))
        self.assertEqual((body['attemptNo'], body['status']), (1, 'SUCCEEDED'))
        self.assertEqual(E._get(job_id)['self_started'], 1)
        self.assertIsNone(E.self_evaluate('no-such-session'))


class AgentFeedbackReportTest(_Base):
    """Agent pipeline: hold judgment carries question-update feedback → report answerFeedback."""

    def setUp(self):
        super().setUp()
        AP.UpdateGateway.update_status = 'hold'
        extra = patch.object(rounds, 'configured_gateway', AP.UpdateGateway)
        extra.start()
        self.patches.append(extra)
        self.project_id = self.make_project(AP.agent_analysis())

    def test_hold_feedback_in_report(self):
        self.play(1)
        self.c.post('/internal/evaluation-jobs', json=job_body())
        result = self.result_body()
        self.assertEqual(be_contract.validate('evaluationJobResult', result), [])
        held = [q for q in result['report']['questions'] if q['updateStatus'] == 'hold']
        self.assertTrue(held)
        self.assertEqual((held[0]['grade'], held[0]['resolution']), ('YELLOW', 'UNVERIFIABLE'))
        self.assertEqual(held[0]['answerFeedback']['weakLogic'], ['근거 없이 단정'])


if __name__ == '__main__':
    unittest.main()
