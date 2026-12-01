"""PVC 줄이기 1단계: AI 호출 로그·흐름 추적을 stdout 으로, 원문 조각 저장 끄기, 운영 로그 설정."""
import json
import logging
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from src import log_setup
from src.ai_eval import ai_log, flow_trace, proposals


class SinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = self.tmp.name + '/lab.sqlite3'
        patcher = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.db, 'PTSSAM_FLOW_TRACE': 'on'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def rows(self, table):
        if not Path(self.db).exists():
            return 0
        with closing(sqlite3.connect(self.db)) as db:
            try:
                return db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            except sqlite3.OperationalError:
                return 0

    def test_stdout_sink_logs_one_json_line_without_bodies_and_skips_sqlite(self):
        with patch.dict(os.environ, {'PTSSAM_LOG_SINK': 'stdout'}), \
                self.assertLogs('ptssam.ai_call', level='INFO') as logs, \
                ai_log.log_context(project_id='p1', purpose='judge_agent'):
            ai_log.record_ai_call(task='judge', model='gpt', status='OK', latency_ms=120, input_tokens=10,
                                  system_prompt='비밀 프롬프트', request={'messages': ['본문']}, response={'x': 1})
        line = json.loads(logs.records[0].getMessage())
        self.assertEqual((line['task'], line['latency_ms'], line['project_id'], line['purpose']),
                         ('judge', 120, 'p1', 'judge_agent'))
        self.assertNotIn('비밀 프롬프트', logs.records[0].getMessage())
        self.assertEqual(self.rows('lab_ai_logs'), 0)

    def test_flow_steps_follow_the_same_sink(self):
        with patch.dict(os.environ, {'PTSSAM_LOG_SINK': 'stdout'}), \
                self.assertLogs('ptssam.flow', level='INFO') as logs:
            flow_trace.record_step(flow='analysis', kind='node', step='ingest', latency_ms=5, input={'big': 'x' * 10})
        self.assertEqual(json.loads(logs.records[0].getMessage())['step'], 'ingest')
        self.assertEqual(self.rows('lab_flow_steps'), 0)

    def test_off_writes_nothing_and_default_keeps_sqlite(self):
        with patch.dict(os.environ, {'PTSSAM_LOG_SINK': 'off'}):
            ai_log.record_ai_call(task='t', model='m', status='OK')
        self.assertEqual(self.rows('lab_ai_logs'), 0)
        with patch.dict(os.environ, {'PTSSAM_LOG_SINK': ''}):
            ai_log.record_ai_call(task='t', model='m', status='OK')
        self.assertEqual(self.rows('lab_ai_logs'), 1)


class DocUnitsTest(unittest.TestCase):
    def test_off_counts_units_without_storing(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'rfp.md'
        path.write_text('# 제목\n\n첫 문단입니다.\n\n둘째 문단입니다.\n', encoding='utf-8')
        row = {'id': 'f1', 'kind': 'RFP', 'stored_path': str(path), 'filename': 'rfp.md'}
        with patch.dict(os.environ, {'PTSSAM_DOC_UNITS': 'off'}), \
                patch('src.ai_eval.interfaces.open_doc_store', side_effect=AssertionError('stored')):
            self.assertGreater(proposals.store_raw_units('p1', row), 0)


class LogSetupTest(unittest.TestCase):
    def test_ptssam_info_is_enabled_and_handler_added_once(self):
        root = logging.getLogger()
        before, root_level, ptssam_level = list(root.handlers), root.level, logging.getLogger('ptssam').level
        try:
            with patch.dict(os.environ, {'PTSSAM_LOG_LEVEL': ''}):
                log_setup.configure_logging()
                log_setup.configure_logging()
            ours = [h for h in root.handlers if getattr(h, '_ptssam', False)]
            self.assertEqual(len(ours), 1)
            self.assertTrue(logging.getLogger('ptssam.session_audio').isEnabledFor(logging.INFO))
        finally:
            root.handlers[:] = before
            root.setLevel(root_level)
            logging.getLogger('ptssam').setLevel(ptssam_level)


if __name__ == '__main__':
    unittest.main()
