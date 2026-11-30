import os
import tempfile
import unittest
from unittest.mock import patch

from src.ai_eval import lab_backend, lab_store
from src.ai_eval.session_policy import SessionFailureBudget


class LabPersistenceTests(unittest.TestCase):
    def test_project_and_session_survive_in_memory_cache_loss(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': directory + '/db.sqlite3'}):
            project = lab_store.create_project('테스트')
            state = {'project_id': project['id'], 'questions': [{'id': 'q1', 'question_text': '질문', 'criterion_key': 'c'}],
                     'index': 0, 'failure_counts': {'c': 1}, 'completed': [], 'history': [], 'ended': False}
            lab_store.save_session('session-1', state)
            lab_backend._sessions.pop('session-1', None)
            restored = lab_backend._get_session('session-1')
            self.assertEqual(restored['budget'].count_for('c'), 1)
            self.assertEqual(lab_backend._session_snapshot('session-1')['question']['id'], 'q1')
            self.assertEqual(len(lab_store.list_sessions(project['id'])), 1)
            lab_store.update_project(project['id'], '변경')
            self.assertEqual(lab_store.get_project(project['id'])['title'], '변경')
            lab_backend._session_snapshot('session-1', end=True)
            lab_backend._sessions.pop('session-1', None)
            self.assertTrue(lab_backend._session_snapshot('session-1')['ended'])
            lab_store.delete_project(project['id'])
            self.assertIsNone(lab_store.get_project(project['id']))
            lab_backend._sessions.pop('session-1', None)


if __name__ == '__main__':
    unittest.main()
