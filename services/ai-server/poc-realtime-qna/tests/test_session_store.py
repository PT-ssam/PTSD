import tempfile
import unittest
from pathlib import Path
from src.ai_eval.session_store import SessionStore


class SessionStoreTest(unittest.TestCase):
    def test_failure_limit_persists_and_resets_by_session(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.sqlite'
            store = SessionStore(path)
            for session in ('one', 'two'):
                store.add_question(session, 'q1', 'cost', 'How much?')
                store.add_question(session, 'q2', 'cost', 'Explain cost')
            retry = store.record('one', 'q1', 'stt', 'STT_FAILURE', None, None)
            self.assertEqual(retry['failed_attempt_count'], 0)
            failure = {'status': 'incomplete', 'criterion_key': 'cost'}
            store.record('one', 'q1', 'a1', 'VALID_TRANSCRIPT', 'answer', failure)
            result = SessionStore(path).record('one', 'q2', 'a2', 'NO_RESPONSE', None, None)
            self.assertTrue(result['related_questions_blocked'])
            self.assertEqual(result['failed_attempt_count'], 2)
            with self.assertRaises(ValueError):
                store.record('one', 'q2', 'a3', 'NO_RESPONSE', None, None)
            self.assertEqual(store.list_questions('two')[0]['failed_attempt_count'], 0)
            self.assertEqual(store.record('one', 'q1', 'a1', 'VALID_TRANSCRIPT', 'answer', failure)['failed_attempt_count'], 2)


if __name__ == '__main__':
    unittest.main()
