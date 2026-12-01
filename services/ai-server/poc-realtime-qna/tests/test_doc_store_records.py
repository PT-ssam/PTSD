"""doc_store 의 작은 기록(요약·판정 지표·현장 질문)은 ai_records(ai_state)에 둔다. 원문은 lab SQLite 에 남는다."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src.ai_eval import ai_state, doc_store


class DocStoreRecordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': str(Path(self.tmp.name) / 'ai-lab.sqlite3'),
                                           'PTSSAM_STATE_DB_PATH': ''})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_judgments_accumulate_per_question(self):
        doc_store.record_judgment('p1', 'q1', '질문 1', 'incomplete', 'r1')
        row = doc_store.record_judgment('p1', 'q1', '질문 1', 'complete', 'r2')
        doc_store.record_judgment('p1', 'q2', '질문 2', 'unclassified', 'r2')
        doc_store.add_field_hit('p1', 'q3', '질문 3')
        doc_store.record_judgment('p2', 'q1', '다른 제안', 'complete', 'r9')
        self.assertEqual((row['asked'], row['complete'], row['incomplete'], row['last_status'], row['last_round_id']),
                         (2, 1, 1, 'complete', 'r2'))
        stats = doc_store.question_stats('p1')
        self.assertEqual(set(stats), {'q1', 'q2', 'q3'})
        self.assertEqual((stats['q2']['hold'], stats['q2']['asked']), (1, 1))
        self.assertEqual((stats['q3']['field_hits'], stats['q3']['asked'], stats['q3']['last_status']), (1, 0, None))

    def test_concurrent_judgments_are_not_lost(self):
        threads = [threading.Thread(target=doc_store.record_judgment, args=('p1', 'q1', '질문', 'incomplete', 'r1'))
                   for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(doc_store.question_stats('p1')['q1']['incomplete'], 8)

    def test_summaries_and_field_questions_round_trip_and_purge(self):
        doc_store.save_summary('p1', 'RFP', 'f1', {'overview': '개요'}, 'm')
        doc_store.save_summary('p1', 'RFP', 'f2', {'overview': '새 개요'}, 'm')   # 같은 종류는 덮어쓴다
        doc_store.add_field_question('p1', '첫 질문', 'q1', 0.9, 'expert')
        doc_store.add_field_question('p1', '둘째 질문', None, None, 'expert')
        doc_store.record_judgment('p1', 'q1', '질문', 'complete', 'r1')
        doc_store.save_summary('p2', 'RFP', 'f9', {'overview': '남는다'}, 'm')
        summaries = doc_store.get_summaries('p1')
        self.assertEqual((summaries['RFP']['overview'], summaries['RFP']['_meta']['file_id']), ('새 개요', 'f2'))
        self.assertEqual([row['text'] for row in doc_store.list_field_questions('p1')], ['첫 질문', '둘째 질문'])

        doc_store.purge_project('p1')
        self.assertEqual((doc_store.get_summaries('p1'), doc_store.question_stats('p1'),
                          doc_store.list_field_questions('p1')), ({}, {}, []))
        self.assertIn('RFP', doc_store.get_summaries('p2'))

    def test_records_live_in_ai_state_not_lab_sqlite(self):
        doc_store.record_judgment('p1', 'q1', '질문', 'complete', 'r1')
        store = ai_state.configured_store()
        self.assertIsNotNone(store.get('question_stats', ai_state.safe_key('p1', 'q1')))
        with doc_store._db() as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn('lab_question_stats', tables)


if __name__ == '__main__':
    unittest.main()
