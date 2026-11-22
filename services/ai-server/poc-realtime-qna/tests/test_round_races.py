"""Race conditions around async judgment and Luna pre-selection (PTSD-97/98) and the 2-failure hold (PTSD-116).

Every scenario runs on the memory store and, when a local Redis is reachable, on Redis too. Fakes only.
"""
import os
import threading
import time
import unittest
from unittest.mock import patch

from src.ai_eval import question_store, rounds as R
from tests import test_rounds as T


def asked_ids(rid, owner):
    return [t['question_id'] for t in R.get_round(rid, owner)['state']['turns'] if t['kind'] in R.ASKED_KINDS]


class RaceScenarios:
    """Mixed into the memory and Redis test classes below."""

    # (a) rapid answers -------------------------------------------------------------------------
    def test_concurrent_answers_to_the_same_turn_hand_out_one_next_question(self):
        started = self.start()
        rid, turn_id = started['round_id'], started['turn']['turn_id']
        results, errors = [], []

        def submit():
            try:
                results.append(R.answer_turn(rid, self.owner, turn_id=turn_id, transcript='동시 제출', duration_sec=3))
            except R.RoundConflict as exc:
                errors.append(exc)
        threads = [threading.Thread(target=submit) for _ in range(6)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual((len(results), len(errors)), (1, 5))          # the round lock serializes; one wins
        self.settle()
        ids = asked_ids(rid, self.owner)
        self.assertEqual(len(ids), len(set(ids)))
        state = R.get_round(rid, self.owner)['state']
        self.assertEqual(len(state['turns'][0]['answer']['parts']), 1)  # recorded once

    def test_rapid_answers_while_judgments_and_selection_are_in_flight(self):
        gate = threading.Event()
        T.FakeGateway.judge_gate = gate                                  # every judgment stays pending
        T.FakeGateway.select_plan = lambda p: {'question_id': p['candidates'][-1]['id'], 'reason': '분산'}
        T.FakeGateway.status_by_question = {'q1': 'incomplete', 'q2': 'incomplete'}
        started = self.start()
        rid, turn = started['round_id'], started['turn']
        seen = []
        for _ in range(4):                                              # answer as fast as possible
            seen.append(turn['turn_id'])
            turn = R.answer_turn(rid, self.owner, turn_id=turn['turn_id'], transcript='빠른 답변', duration_sec=1)['turn']
        gate.set()
        self.settle()
        while turn:
            turn = R.answer_turn(rid, self.owner, turn_id=turn['turn_id'], transcript='나머지', duration_sec=1)['turn']
            self.settle()
        ids = asked_ids(rid, self.owner)
        self.assertEqual(len(ids), len(set(ids)), ids)
        state = R.get_round(rid, self.owner)['state']
        self.assertTrue(all(t.get('judgment_status') == 'done' for t in state['turns'] if t['kind'] in R.ASKED_KINDS))

    # (b) follow-ups landing while a selection is in flight ----------------------------------------
    def test_stale_selection_loses_to_followups_inserted_meanwhile(self):
        first_call = threading.Event()
        release = threading.Event()
        calls = []

        def plan(payload):
            calls.append(payload)
            if len(calls) == 1:                    # the start-time selection is slow and picks a pool question
                first_call.set()
                release.wait(5)
                return {'question_id': payload['candidates'][-1]['id'], 'reason': '늦은 선택'}
            return {'question_id': payload['candidates'][0]['id'], 'reason': '꼬리질문 우선'}
        T.FakeGateway.select_plan = plan
        T.FakeGateway.status_by_question = {'q1': 'incomplete'}
        started = self.start()
        rid = started['round_id']
        self.assertTrue(first_call.wait(5))
        second = self.answer(rid, started['turn']['turn_id'])['turn']   # judgment queues follow-ups (qver+1)
        R.wait_background(rid, kinds=('judge',), timeout=10)
        release.set()                                                   # the stale selection now tries to store
        self.settle()
        store = question_store.open_question_store()
        state = R.get_round(rid, self.owner)['state']
        followups = {q['id'] for q in state['questions'] if q.get('origin') == 'DYNAMIC'}
        chosen = store.get_next(rid)
        self.assertIsNotNone(chosen)
        self.assertIn(chosen['id'], followups)       # the pre-follow-up pick (a pool question) was rejected
        self.assertEqual(self.answer(rid, second['turn_id'])['turn']['kind'], 'FOLLOWUP')

    def test_set_next_rejects_a_version_read_before_followups(self):
        started = self.start()
        rid = started['round_id']
        self.settle()
        store = question_store.open_question_store()
        version = store.version(rid)
        store.add_followups(rid, [{'id': 'fx', 'criterion_key': '보안/세부1', 'question_text': '꼬리', 'asker': 'J2',
                                   'evidence_refs': [{'file_id': 'f', 'source_type': 'RFP', 'locator': 'p', 'quote': 'q'}]}])
        self.assertIsNone(store.get_next(rid))
        self.assertFalse(store.set_next(rid, 'q3', version, 'stale'))
        self.assertTrue(store.set_next(rid, 'q3', store.version(rid), 'fresh'))

    # (c) restart with unjudged answers -----------------------------------------------------------
    def test_judgments_lost_to_a_restart_are_rerun(self):
        started = self.start()
        rid = started['round_id']
        with patch.object(R, '_background', lambda *a, **k: None):     # the worker "dies" with the process
            second = self.answer(rid, started['turn']['turn_id'])['turn']
        state = R.get_round(rid, self.owner)['state']
        self.assertEqual(state['turns'][0]['judgment_status'], 'pending')
        store = question_store.open_question_store()
        self.assertEqual(store.pending_jobs(rid), 1)                     # stale counter (survives in Redis)
        if os.environ.get('PTSSAM_QUESTION_STORE') == 'memory':
            question_store.reset_for_tests()                            # memory store is gone after a restart
        self.answer(rid, second['turn_id'])                             # the next request recovers the orphan
        self.settle()
        state = R.get_round(rid, self.owner)['state']
        self.assertEqual([t['judgment_status'] for t in state['turns'][:2]], ['done', 'done'])
        self.assertEqual(question_store.open_question_store().pending_jobs(rid), 0)

    def test_end_after_restart_rejudges_before_the_report(self):
        started = self.start()
        rid = started['round_id']
        with patch.object(R, '_background', lambda *a, **k: None):
            self.answer(rid, started['turn']['turn_id'])
        self.a.post(f'/api/rounds/{rid}/end', json={'reason': 'user'})
        self.assertEqual(self.a.get(f'/api/rounds/{rid}/report').status_code, 200)
        state = R.get_round(rid, self.owner)['state']
        self.assertEqual(state['turns'][0]['judgment_status'], 'done')

    def test_startup_recovery_resumes_judgments_and_reports_without_any_request(self):
        started = self.start()
        rid = started['round_id']
        other = self.start()                                           # a second round: its report thread "dies"
        with patch.object(R, '_background', lambda *a, **k: None):
            self.answer(rid, started['turn']['turn_id'])
            self.answer(other['round_id'], other['turn']['turn_id'])
        with patch.object(R, '_spawn', lambda *a: None):
            self.a.post(f"/api/rounds/{other['round_id']}/end", json={'reason': 'user'})
        self.assertEqual(R.get_round(other['round_id'], self.owner)['state']['status'], 'REPORTING')
        self.settle()                                                   # /end already re-ran that round's judgment
        if os.environ.get('PTSSAM_QUESTION_STORE') == 'memory':
            question_store.reset_for_tests()                            # process restart
        summary = R.recover_interrupted_rounds()                        # what the startup hook runs
        self.settle()
        # the stuck report's judgment was already re-run by /end itself; the in-progress round's is re-run here
        self.assertEqual(summary, {'judgments': 1, 'reports': 1, 'failed': 0})
        self.assertEqual(R.get_round(rid, self.owner)['state']['turns'][0]['judgment_status'], 'done')
        reported = R.get_round(other['round_id'], self.owner)['state']
        self.assertEqual((reported['status'], reported['turns'][0]['judgment_status']), ('REPORTED', 'done'))
        self.assertEqual(R.recover_interrupted_rounds(), {'judgments': 0, 'reports': 0, 'failed': 0})   # idempotent

    def test_startup_recovery_isolates_a_failing_round(self):
        first, second = self.start(), self.start()
        with patch.object(R, '_background', lambda *a, **k: None):
            self.answer(first['round_id'], first['turn']['turn_id'])
            self.answer(second['round_id'], second['turn']['turn_id'])
        real = R._sync_store

        def flaky(state):
            if state['round_id'] == first['round_id']:
                raise question_store.QuestionStoreUnavailable('redis down')
            return real(state)
        with patch.object(R, '_sync_store', flaky), self.assertLogs('ptssam.rounds', level='ERROR'):
            summary = R.recover_interrupted_rounds()
        self.settle()
        self.assertEqual((summary['judgments'], summary['failed']), (1, 1))
        self.assertEqual(R.get_round(second['round_id'], self.owner)['state']['turns'][0]['judgment_status'], 'done')

    # (d) "다음 질문으로" racing a judgment that completes ---------------------------------------------
    def test_return_next_while_an_earlier_judgment_completes(self):
        gate = threading.Event()
        T.FakeGateway.judge_gate = gate
        T.FakeGateway.status_by_question = {'q1': 'incomplete'}
        started = self.start()
        rid = started['round_id']
        second = self.answer(rid, started['turn']['turn_id'])['turn']   # q1 judgment pending (will add follow-ups)
        hit = self.a.post(f'/api/rounds/{rid}/interrupt-check',
                          json={'turn_id': second['turn_id'], 'partial_transcript': T.LONG_PARTIAL, 'elapsed_sec': 10}).json()
        self.assertTrue(hit['interrupt'])
        self.answer(rid, hit['turn']['turn_id'], '용량은 확인하겠습니다.')
        timer = threading.Timer(0.01, gate.set)
        timer.start()
        moved = self.a.post(f'/api/rounds/{rid}/return', json={'choice': 'next'}).json()
        timer.join()
        self.settle()
        turn = moved['turn']
        while turn:
            turn = self.answer(rid, turn['turn_id'])['turn']
            self.settle()
        ids = asked_ids(rid, self.owner)
        self.assertEqual(len(ids), len(set(ids)), ids)
        state = R.get_round(rid, self.owner)['state']
        self.assertTrue(all(t.get('judgment_status') == 'done' for t in state['turns'] if t['kind'] in R.ASKED_KINDS))
        self.assertTrue(any(q.get('origin') == 'DYNAMIC' for q in state['questions']))   # q1's follow-ups landed

    # PTSD-116: 2-failure hold -----------------------------------------------------------------------
    def test_unclassified_twice_on_one_detail_holds_its_other_questions(self):
        analysis = T.make_analysis()
        for q in analysis['questions'][:3]:
            q['criterion_key'] = '보안/공유세부'          # q1, q2, q3 check the same detail
        self.project_id = self.make_project(analysis)
        T.FakeGateway.status_by_question = {'q1': 'unclassified', 'q2': 'unclassified'}
        started = self.start()
        rid = started['round_id']
        turn = self.answer(rid, started['turn']['turn_id'])['turn']
        self.settle()
        self.assertEqual(R.get_round(rid, self.owner)['state']['failure_counts']['보안/공유세부'], 1)
        while turn:
            turn = self.answer(rid, turn['turn_id'])['turn']
            self.settle()
        state = R.get_round(rid, self.owner)['state']
        asked = asked_ids(rid, self.owner)
        self.assertEqual(state['failure_counts']['보안/공유세부'], 2)
        self.assertEqual(asked[:2], ['q1', 'q2'])
        self.assertNotIn('q3', asked)                                   # held after the second failure
        self.assertTrue({'q4', 'q5', 'q6'} <= set(asked))

    def test_model_error_is_not_counted_but_empty_answer_counts_once(self):
        T.FakeGateway.status_by_question = {}
        started = self.start()
        rid = started['round_id']
        original = T.FakeGateway._ptssam_answer_judgment

        def failing(gateway, payload, schema):
            raise RuntimeError('luna timeout')
        with patch.object(T.FakeGateway, '_ptssam_answer_judgment', failing):
            second = self.answer(rid, started['turn']['turn_id'])['turn']
            self.settle()
        state = R.get_round(rid, self.owner)['state']
        self.assertEqual(state['turns'][0]['judgment_status'], 'failed')
        self.assertNotIn('보안/세부1', state['failure_counts'])         # a model error is not the presenter's failure
        self.answer(rid, second['turn_id'], text='')                   # real non-answer: one failure, no model call
        self.settle()
        state = R.get_round(rid, self.owner)['state']
        self.assertEqual(state['failure_counts']['보안/세부2'], 1)
        self.assertEqual(state['turns'][1]['judgment']['rationale'], '답변이 없었습니다.')

    def test_two_failures_hold_only_that_detail_and_reset_next_round(self):
        T.FakeGateway.dynamic_count = 2
        T.FakeGateway.status_by_question = {'q1': 'incomplete'}
        started = self.start()
        rid = started['round_id']
        second = self.answer(rid, started['turn']['turn_id'])['turn']
        self.settle()
        follow = self.answer(rid, second['turn_id'])['turn']
        state = R.get_round(rid, self.owner)['state']
        follow_qid = next(t['question_id'] for t in state['turns'] if t['id'] == follow['turn_id'])
        self.assertEqual(R._question(state, follow_qid)['criterion_key'], '보안/세부1')
        T.FakeGateway.status_by_question[follow_qid] = 'incomplete'
        turn = self.answer(rid, follow['turn_id'])['turn']
        self.settle()
        state = R.get_round(rid, self.owner)['state']
        self.assertEqual(state['failure_counts']['보안/세부1'], 2)
        held = [q['id'] for q in state['questions'] if q['criterion_key'] == '보안/세부1' and q['id'] not in asked_ids(rid, self.owner)]
        self.assertTrue(held)
        while turn:
            turn = self.answer(rid, turn['turn_id'])['turn']
            self.settle()
        asked = asked_ids(rid, self.owner)
        self.assertFalse(set(held) & set(asked))                       # held for this round …
        self.assertTrue({'q3', 'q4', 'q5', 'q6'} <= set(asked))        # … other details (same parent) still asked
        T.FakeGateway.status_by_question = {}
        new = self.start()                                             # … and the next round starts fresh
        state = R.get_round(new['round_id'], self.owner)['state']
        self.assertEqual(state['failure_counts'], {})
        self.assertEqual(new['turn']['text'], T.make_analysis()['questions'][0]['question_text'])


class MemoryRaceTest(RaceScenarios, T.RoundApiTest):
    pass


@unittest.skipUnless(T.REDIS_ENV, 'Redis is not reachable')
class RedisRaceTest(RaceScenarios, T.RedisRoundTest):
    pass


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    names = [name for name in dir(RaceScenarios) if name.startswith('test_')]
    for case in (MemoryRaceTest, RedisRaceTest):
        if case is RedisRaceTest and not T.REDIS_ENV:
            continue
        for name in names:
            suite.addTest(case(name))
    return suite


if __name__ == '__main__':
    unittest.main()
