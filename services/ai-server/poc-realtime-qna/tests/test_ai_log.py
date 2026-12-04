import json
import logging
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import ai_log, lab_auth
from src.ai_eval.ai_log import bind, log_context
from src.ai_eval.bedrock_gateway import OpenAIStructuredGateway, StructuredOutputError

PASSWORD = 'correct horse battery staple'
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['a'], 'properties': {'a': {'type': 'string'}}}


def completion(content, refusal=None, finish='stop'):
    usage = SimpleNamespace(prompt_tokens=11, completion_tokens=7,
                            model_dump=lambda: {'prompt_tokens': 11, 'completion_tokens': 7})
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, refusal=refusal),
                                                    finish_reason=finish)], usage=usage, model='gpt-6-luna-x')


class FakeClient:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        self.kwargs = []

    def create(self, **kwargs):
        self.kwargs.append(kwargs)
        item = self.outputs.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3',
                                           'PTSSAM_VECTOR_BACKEND': 'sqlite', 'OPENAI_API_KEY': 'test-key'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def rows(self, table='lab_ai_logs'):
        db = ai_log.connect()
        try:
            return [dict(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY id')]
        finally:
            db.close()

    def gateway(self, outputs):
        gateway = OpenAIStructuredGateway()
        gateway._client = FakeClient(outputs)
        return gateway


class GatewayLoggingTest(TempDbCase):
    def call(self, gateway, task='session_updates'):
        return gateway.generate_json(task=task, schema_name='t', schema=SCHEMA, system_prompt='시스템 지시',
                                     payload={'q': '질문'})

    def test_success_row_has_context_tokens_and_effort(self):
        with log_context(project_id='p1', round_id='r1', turn_id='t1', purpose='answer_judgment', user_id='u1'):
            result = self.call(self.gateway([completion('{"a": "응답"}')]))
        self.assertEqual(result.data, {'a': '응답'})
        [row] = self.rows()
        self.assertEqual((row['status'], row['task'], row['model'], row['reasoning_effort']),
                         ('OK', 'session_updates', 'gpt-6-luna', 'low'))
        self.assertEqual((row['project_id'], row['round_id'], row['turn_id'], row['purpose'], row['user_id']),
                         ('p1', 'r1', 't1', 'answer_judgment', 'u1'))
        self.assertEqual((row['input_tokens'], row['output_tokens'], row['retry_count']), (11, 7, 0))
        self.assertEqual(row['system_prompt'], '시스템 지시')
        self.assertEqual(json.loads(row['request_json'])['payload'], {'q': '질문'})
        self.assertEqual(json.loads(row['response_json'])['content'], {'a': '응답'})
        self.assertIsNotNone(row['latency_ms'])
        self.assertTrue(row['prompt_version'])

    def test_schema_failure_then_success_and_exceptions_are_logged(self):
        self.call(self.gateway([completion('{"b": 1}'), completion('{"a": "ok"}')]))
        first, second = self.rows()
        self.assertEqual((first['status'], first['retry_count']), ('ERROR', 0))
        self.assertIn('Schema validation failed', first['error'])
        self.assertEqual((second['status'], second['retry_count']), ('OK', 1))
        self.assertEqual(len(json.loads(second['request_json'])['followup_messages']), 2)
        with self.assertRaises(RuntimeError):
            self.call(self.gateway([RuntimeError('network down')]))
        with self.assertRaises(StructuredOutputError):
            self.call(self.gateway([completion(None, refusal='no')]))
        errors = self.rows()[2:]
        self.assertEqual([r['status'] for r in errors], ['ERROR', 'ERROR'])
        self.assertIn('network down', errors[0]['error'])
        self.assertIn('refused', errors[1]['error'])

    def test_worker_threads_keep_tags_with_bind(self):
        gateway = self.gateway([completion('{"a": "1"}'), completion('{"a": "2"}')])
        with log_context(project_id='p9', purpose='initial_questions'):
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(lambda f: f(), [bind(lambda: self.call(gateway, 'initial_questions'))] * 2))
        self.assertEqual([(r['project_id'], r['purpose']) for r in self.rows()], [('p9', 'initial_questions')] * 2)

    def test_logging_failure_never_breaks_the_call(self):
        with patch.object(ai_log, 'connect', side_effect=OSError('disk full')):
            self.assertEqual(self.call(self.gateway([completion('{"a": "x"}')])).data, {'a': 'x'})

    def test_truncation_and_pruning(self):
        ai_log.record_ai_call(task='t', model='m', status='OK', response='가' * (ai_log.MAX_TEXT_CHARS + 50))
        self.assertLess(len(self.rows()[0]['response_json']), ai_log.MAX_TEXT_CHARS + 100)
        self.assertIn('truncated', self.rows()[0]['response_json'])
        with patch.object(ai_log, 'MAX_ROWS', 3), patch.object(ai_log, 'PRUNE_EVERY', 1):
            for _ in range(6):
                ai_log.record_ai_call(task='t', model='m', status='OK')
        self.assertEqual(len(self.rows()), 3)


class AppLogHandlerTest(TempDbCase):
    def setUp(self):
        super().setUp()
        self.handler = ai_log.install_log_handler()

    def tearDown(self):
        for name in ('', 'uvicorn'):
            logging.getLogger(name).removeHandler(self.handler)
        super().tearDown()

    def test_levels_context_and_exceptions(self):
        logging.getLogger('ptssam.test').info('분석 시작 %s', 'p1')
        logging.getLogger('somelib').info('noise')
        logging.getLogger('somelib').warning('lib warning')
        with log_context(project_id='p2'):
            try:
                raise ValueError('bad')
            except ValueError:
                logging.getLogger('ptssam.test').exception('실패')
        rows = self.rows('lab_app_logs')
        self.assertEqual([(r['level'], r['logger'], r['message']) for r in rows],
                         [('INFO', 'ptssam.test', '분석 시작 p1'), ('WARNING', 'somelib', 'lib warning'),
                          ('ERROR', 'ptssam.test', '실패')])
        self.assertIn('ValueError: bad', rows[2]['exc_text'])
        self.assertEqual(rows[2]['project_id'], 'p2')

    def test_handler_survives_db_errors(self):
        with patch.object(ai_log, 'connect', side_effect=OSError('locked')):
            logging.getLogger('ptssam.test').warning('still fine')  # must not raise


if __name__ == '__main__':
    unittest.main()
