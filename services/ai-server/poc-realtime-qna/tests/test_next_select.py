"""Luna next-question pre-selection: used when ready and valid, rule fallback otherwise, never awaited (fakes only)."""
import os
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from src.ai_eval import question_store, rounds as R
from tests import test_rounds as T


def pick(question_id_of):
    return lambda payload: {'question_id': question_id_of(payload), 'reason': '위원 분산'}


class NextSelectApiTest(T.RoundApiTest):
    def turn_question(self, rid, turn_id):
        state = R.get_round(rid, self.owner)['state']
        return next(t for t in state['turns'] if t['id'] == turn_id)

    def test_selection_is_used_when_ready(self):
        T.FakeGateway.select_plan = pick(lambda p: p['candidates'][-1]['id'])   # not the rule's first choice
        started = self.start()
        rid = started['round_id']
        self.settle()                                                  # the start-time selection has landed
        self.assertEqual(question_store.open_question_store().get_next(rid)['id'], 'q6')
        result = self.answer(rid, started['turn']['turn_id'])
        self.assertEqual(result['turn']['text'], T.make_analysis()['questions'][5]['question_text'])
        turn = self.turn_question(rid, result['turn']['turn_id'])
        self.assertEqual((turn['selected_by'], turn['selection_reason']), ('luna', '위원 분산'))
        public = self.a.get(f'/api/rounds/{rid}').json()['turns']
        self.assertNotIn('selection_reason', public[-1])               # admin traces only
        purposes = [p for name, _, p in T.FakeGateway.requests if name == 'ptssam_next_question_select']
        self.assertTrue(purposes and {'judge_distribution', 'unresolved_criteria', 'candidates', 'last_answer'} <= set(purposes[0]))

    def test_failure_falls_back_to_rule_order(self):
        def broken(payload):
            raise RuntimeError('luna down')
        T.FakeGateway.select_plan = broken
        started = self.start()
        rid = started['round_id']
        self.settle()
        result = self.answer(rid, started['turn']['turn_id'])
        self.assertEqual(result['turn']['text'], T.make_analysis()['questions'][1]['question_text'])   # q2
        self.assertEqual(self.turn_question(rid, result['turn']['turn_id'])['selected_by'], 'rule')

    def test_late_selection_is_discarded(self):
        T.FakeGateway.select_plan = pick(lambda p: p['candidates'][-1]['id'])
        with patch.dict(os.environ, {'PTSSAM_NEXT_SELECT_TIMEOUT_SEC': '-1'}):   # every answer counts as too late
            started = self.start()
            rid = started['round_id']
            self.settle()
            self.assertIsNone(question_store.open_question_store().get_next(rid))
            result = self.answer(rid, started['turn']['turn_id'])
        self.assertEqual(self.turn_question(rid, result['turn']['turn_id'])['selected_by'], 'rule')

    def test_answer_never_waits_for_the_selector(self):
        import threading, time
        gate = threading.Event()

        def slow(payload):
            gate.wait(5)
            return {'question_id': payload['candidates'][-1]['id'], 'reason': '늦음'}
        T.FakeGateway.select_plan = slow
        started = self.start()
        began = time.perf_counter()
        result = self.answer(started['round_id'], started['turn']['turn_id'])
        self.assertLess(time.perf_counter() - began, 1.5)
        self.assertEqual(self.turn_question(started['round_id'], result['turn']['turn_id'])['selected_by'], 'rule')
        gate.set()

    def test_followups_invalidate_the_selection_and_are_reselected(self):
        T.FakeGateway.status_by_question = {'q1': 'incomplete'}
        started = self.start()
        rid = started['round_id']
        second = self.answer(rid, started['turn']['turn_id'])['turn']   # judgment queues follow-ups meanwhile
        self.settle()
        store = question_store.open_question_store()
        chosen = store.get_next(rid)
        state = R.get_round(rid, self.owner)['state']
        followups = {q['id'] for q in state['questions'] if q.get('origin') == 'DYNAMIC'}
        self.assertIn(chosen['id'], followups)          # re-selected after the queue changed (not the stale pool pick)
        nxt = self.answer(rid, second['turn_id'])['turn']
        self.assertEqual(nxt['kind'], 'FOLLOWUP')

    def test_no_question_is_asked_twice(self):
        T.FakeGateway.select_plan = pick(lambda p: p['candidates'][-1]['id'])
        T.FakeGateway.status_by_question = {'q1': 'incomplete', 'q3': 'incomplete'}
        started = self.start()
        rid = started['round_id']
        turn = started['turn']
        while turn:
            self.settle()
            turn = self.answer(rid, turn['turn_id'])['turn']
        self.settle()
        asked = [t['question_id'] for t in R.get_round(rid, self.owner)['state']['turns'] if t['kind'] in R.ASKED_KINDS]
        self.assertEqual(len(asked), len(set(asked)))
        self.assertTrue({'q1', 'q2', 'q3', 'q4', 'q5', 'q6'} <= set(asked))

    def test_stale_next_pointing_at_an_asked_question_falls_back(self):
        started = self.start()
        rid = started['round_id']
        self.settle()
        store = question_store.open_question_store()
        store.clear_next(rid)
        self.assertTrue(store.set_next(rid, 'q1', store.version(rid), 'already asked'))   # q1 is the current turn
        result = self.answer(rid, started['turn']['turn_id'])
        self.assertNotEqual(result['turn']['text'], T.make_analysis()['questions'][0]['question_text'])
        self.assertEqual(self.turn_question(rid, result['turn']['turn_id'])['selected_by'], 'rule')


class NextSelectUnitTest(unittest.TestCase):
    def test_invalid_id_is_not_applied(self):
        class Gateway:
            def generate_json(self, **kwargs):
                return SimpleNamespace(data={'question_id': 'not-a-candidate', 'reason': 'x'})
        with patch.object(R, 'configured_gateway', Gateway):
            choice = R.next_select_call({}, [{'id': 'a'}, {'id': 'b'}])
        self.assertEqual(choice['status'], 'invalid')
        self.assertFalse(R.next_select_store('r', choice, 0, []))

    def test_memory_store_versioned_next(self):
        store = question_store.MemoryQuestionStore()
        ref = {'file_id': 'f', 'source_type': 'RFP', 'locator': 'p', 'quote': 'q'}
        store.load('r', [{'id': f'q{i}', 'criterion_key': f'c/{i}', 'queue_score': 1_000_000 + i, 'evidence_refs': [ref]}
                         for i in range(3)])
        version = store.version('r')
        self.assertTrue(store.set_next('r', 'q2', version, 'why'))
        self.assertEqual(store.get_next('r'), {'id': 'q2', 'reason': 'why'})
        store.add_followups('r', [{'id': 'f1', 'criterion_key': 'c/0'}])
        self.assertIsNone(store.get_next('r'))                       # invalidated by the follow-up
        self.assertFalse(store.set_next('r', 'q2', version, 'stale'))  # a selection made before is rejected
        self.assertEqual(store.take('r', 'q2')['id'], 'q2')
        self.assertIsNone(store.take('r', 'q2'))                     # never handed out twice

    def test_rule_fallback_rotates_away_from_the_same_judge(self):
        store = question_store.MemoryQuestionStore()
        ref = {'file_id': 'f', 'source_type': 'RFP', 'locator': 'p', 'quote': 'q'}
        questions = [{'id': 'a', 'asker': 'J1', 'criterion_key': 'x/1', 'queue_score': 1, 'origin': 'POOL', 'evidence_refs': [ref]},
                     {'id': 'b', 'asker': 'J1', 'criterion_key': 'x/2', 'queue_score': 2, 'origin': 'POOL', 'evidence_refs': [ref]},
                     {'id': 'c', 'asker': 'J3', 'criterion_key': 'x/3', 'queue_score': 3, 'origin': 'POOL', 'evidence_refs': [ref]}]
        store.load('r', questions)
        state = {'round_id': 'r', 'questions': questions, 'turns': [{'kind': 'QUESTION', 'judge_key': 'J1', 'question_id': 'z'}]}
        self.assertEqual(R._rule_pick(state, store, [])['id'], 'c')   # J1 just asked → J3's question first
        state['turns'][0]['judge_key'] = 'J2'
        self.assertEqual(R._rule_pick(state, store, [])['id'], 'a')


@unittest.skipUnless(T.REDIS_ENV, 'Redis is not reachable')
class RedisNextStoreTest(unittest.TestCase):
    def test_redis_versioned_next_and_take(self):
        with patch.dict(os.environ, T.REDIS_ENV):
            question_store.reset_for_tests()
            store = question_store.open_question_store()
            rid = uuid.uuid4().hex
            ref = {'file_id': 'f', 'source_type': 'RFP', 'locator': 'p', 'quote': 'q'}
            try:
                store.load(rid, [{'id': f'q{i}', 'criterion_key': f'c/{i}', 'queue_score': 1_000_000 + i, 'evidence_refs': [ref]}
                                 for i in range(3)])
                version = store.version(rid)
                self.assertTrue(store.set_next(rid, 'q1', version, 'why'))
                self.assertEqual(store.get_next(rid), {'id': 'q1', 'reason': 'why'})
                store.add_followups(rid, [{'id': 'f1', 'criterion_key': 'c/0'}])
                self.assertIsNone(store.get_next(rid))
                self.assertFalse(store.set_next(rid, 'q1', version, 'stale'))
                self.assertEqual(store.take(rid, 'q1')['id'], 'q1')
                self.assertIsNone(store.take(rid, 'q1'))
                self.assertEqual([q['id'] for q in store.peek(rid, 5, exclude=['q2'])], ['f1', 'q0'])
            finally:
                store.delete(rid)
                question_store.reset_for_tests()


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(NextSelectUnitTest))
    suite.addTests(loader.loadTestsFromTestCase(RedisNextStoreTest))
    for name in loader.getTestCaseNames(NextSelectApiTest):
        if name in NextSelectApiTest.__dict__:
            suite.addTest(NextSelectApiTest(name))
    return suite


if __name__ == '__main__':
    unittest.main()
