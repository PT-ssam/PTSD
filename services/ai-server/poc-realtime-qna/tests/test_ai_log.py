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

from src.ai_eval import ai_log, lab_admin, lab_auth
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


class AdminLogApiTest(TempDbCase):
    def setUp(self):
        super().setUp()
        lab_admin.create_user('admin@example.com', 'ADMIN', PASSWORD)
        app = FastAPI()
        app.middleware('http')(lab_auth.auth_middleware)
        app.include_router(lab_auth.router)
        app.include_router(lab_admin.router)
        self.app = app
        self.admin, self.user = TestClient(app), TestClient(app)
        self.admin.post('/api/auth/login', json={'email': 'admin@example.com', 'password': PASSWORD})
        self.user.post('/api/auth/register', json={'email': 'user@example.com', 'password': PASSWORD})
        for i in range(5):
            ai_log.record_ai_call(task='initial_questions' if i < 3 else 'session_updates', model='terra' if i < 3 else 'luna',
                                  status='ERROR' if i == 4 else 'OK', error='timeout' if i == 4 else None,
                                  latency_ms=100 * (i + 1), input_tokens=10, output_tokens=5,
                                  project_id='p1' if i < 3 else None, round_id='r1' if i >= 3 else None,
                                  purpose='initial_questions', request={'payload': {'n': i}},
                                  response={'content': {'question': f'질문 {i} 오렌지라인'}})
        logging.getLogger('ptssam.x').addHandler(handler := ai_log.DBLogHandler())
        logging.getLogger('ptssam.x').setLevel(logging.INFO)
        logging.getLogger('ptssam.x').info('정보 메시지')
        logging.getLogger('ptssam.x.sub').error('오류 메시지')
        logging.getLogger('ptssam.x').removeHandler(handler)

    def tearDown(self):
        self.admin.close(); self.user.close()
        super().tearDown()

    def test_admin_only(self):
        for path in ('/api/admin/ai-logs', '/api/admin/ai-logs/stats', '/api/admin/ai-logs/1', '/api/admin/app-logs'):
            self.assertEqual(TestClient(self.app).get(path).status_code, 401, path)
            self.assertEqual(self.user.get(path).status_code, 403, path)
            self.assertEqual(self.admin.get(path).status_code, 200, path)

    def test_list_filters_and_pagination(self):
        items = self.admin.get('/api/admin/ai-logs').json()['items']
        self.assertEqual([i['id'] for i in items], [5, 4, 3, 2, 1])
        self.assertEqual(items[0]['preview'], 'timeout')
        self.assertIn('오렌지라인', items[1]['preview'])
        self.assertEqual(items[1]['tokens'], 15)
        get = lambda **q: [i['id'] for i in self.admin.get('/api/admin/ai-logs', params=q).json()['items']]
        self.assertEqual(get(task='session_updates'), [5, 4])
        self.assertEqual(get(status='error'), [5])
        self.assertEqual(get(project_id='p1'), [3, 2, 1])
        self.assertEqual(get(round_id='r1', model='luna'), [5, 4])
        self.assertEqual(get(q='질문 2'), [3])
        self.assertEqual(get(since='2000-01-01', until='2999-01-01'), [5, 4, 3, 2, 1])
        self.assertEqual(get(until='2000-01-01'), [])
        page = self.admin.get('/api/admin/ai-logs', params={'limit': 2}).json()
        self.assertEqual(([i['id'] for i in page['items']], page['next_before_id']), ([5, 4], 4))
        self.assertEqual(get(limit=2, before_id=4), [3, 2])
        self.assertIsNone(self.admin.get('/api/admin/ai-logs', params={'limit': 10}).json()['next_before_id'])
        ai_log.record_ai_call(task='embedding', model='bge', status='OK', latency_ms=1)
        self.assertEqual(get(exclude_embeddings='true')[0], 5)
        self.assertEqual(get(task='embedding'), [6])
        stats = self.admin.get('/api/admin/ai-logs/stats').json()
        self.assertEqual((stats['llm']['calls'], stats['embedding']['calls'], stats['total']['calls']), (5, 1, 6))

    def test_detail_and_stats(self):
        detail = self.admin.get('/api/admin/ai-logs/2').json()
        self.assertEqual(detail['request'], {'payload': {'n': 1}})
        self.assertEqual(detail['response']['content']['question'], '질문 1 오렌지라인')
        self.assertEqual(self.admin.get('/api/admin/ai-logs/999').status_code, 404)
        stats = self.admin.get('/api/admin/ai-logs/stats').json()
        self.assertEqual((stats['total']['calls'], stats['total']['errors'], stats['total']['error_rate']), (5, 1, 0.2))
        self.assertEqual((stats['total']['avg_latency_ms'], stats['total']['p95_latency_ms']), (300, 500))
        self.assertEqual(stats['total']['input_tokens'], 50)
        by_task = {g['task']: g for g in stats['by_task']}
        self.assertEqual((by_task['initial_questions']['calls'], by_task['session_updates']['errors']), (3, 1))
        self.assertEqual({g['model'] for g in stats['by_model']}, {'terra', 'luna'})
        self.assertEqual(stats['facets']['tasks'], ['initial_questions', 'session_updates'])
        self.assertEqual(stats['facets']['projects'], [{'id': 'p1', 'title': None}])

    def test_app_logs_filters(self):
        get = lambda **q: [i['message'] for i in self.admin.get('/api/admin/app-logs', params=q).json()['items']]
        self.assertEqual(get(), ['오류 메시지', '정보 메시지'])
        self.assertEqual(get(level='ERROR'), ['오류 메시지'])
        self.assertEqual(get(logger='ptssam.x'), ['오류 메시지', '정보 메시지'])
        self.assertEqual(get(logger='ptssam.x.sub'), ['오류 메시지'])
        self.assertEqual(get(q='정보'), ['정보 메시지'])
        page = self.admin.get('/api/admin/app-logs', params={'limit': 1}).json()
        self.assertEqual(get(limit=1, before_id=page['next_before_id']), ['정보 메시지'])


if __name__ == '__main__':
    unittest.main()
