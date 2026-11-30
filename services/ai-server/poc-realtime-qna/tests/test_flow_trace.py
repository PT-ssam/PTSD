import json
import operator
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from typing import Annotated, TypedDict
from unittest.mock import patch

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.testclient import TestClient
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from src.ai_eval import ai_log, flow_trace, lab_admin, lab_auth, lab_store, question_store, tracing

PASSWORD = 'correct horse battery staple'


class FlowBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.tmp.name + '/lab.sqlite3',
                                           'PTSSAM_VECTOR_BACKEND': 'sqlite', 'PTSSAM_QUESTION_STORE': 'memory'})
        self.env.start()
        os.environ.pop('PTSSAM_FLOW_TRACE', None)
        question_store.reset_for_tests()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def steps(self, where='1=1', params=()):
        with closing(ai_log.connect()) as db:
            return [dict(r) for r in db.execute(f'SELECT * FROM lab_flow_steps WHERE {where} ORDER BY id', params)]


class SanitizeTest(unittest.TestCase):
    def test_redacts_secrets_bytes_vectors_and_bounds_size(self):
        out = flow_trace.sanitize({'password': 'x', 'API_KEY': 'k', 'nested': {'Authorization': 'Bearer z', 'ok': 1},
                                   'audio': b'\x00' * 10, 'vec': [0.1] * 50, 'long': 'a' * 20000, 'empty_token': ''})
        self.assertEqual(out['password'], '<redacted>')
        self.assertEqual(out['API_KEY'], '<redacted>')
        self.assertEqual(out['nested'], {'Authorization': '<redacted>', 'ok': 1})
        self.assertEqual(out['audio'], '<10 bytes>')
        self.assertIn('벡터', out['vec'])
        self.assertLess(len(out['long']), 12100)
        self.assertEqual(out['empty_token'], '')  # nothing to hide
        json.dumps(out)


class Branch(TypedDict, total=False):
    n: int


class State(TypedDict, total=False):
    api_key: str
    results: Annotated[list, operator.add]


def _toy_graph(fail: bool = False):
    def split(state):
        return {}

    def fan(state):
        return [Send('work', {'n': i}) for i in range(3)]

    def work(state):
        time.sleep(0.02)
        if fail and state['n'] == 1:
            raise RuntimeError('boom in branch')
        return {'results': [state['n'] * 2]}

    def finalize(state):
        return {}

    g = StateGraph(State)
    g.add_node('split', split)
    g.add_node('work', work)
    g.add_node('finalize', finalize)
    g.add_edge(START, 'split')
    g.add_conditional_edges('split', fan, ['work'])
    g.add_edge('work', 'finalize')
    g.add_edge('finalize', END)
    return g.compile()


class GraphHookTest(FlowBase):
    def test_every_node_including_parallel_branches_is_recorded_with_state_in_and_out(self):
        graph = _toy_graph()
        with tracing.graph_context(metadata={'project_id': 'p1', 'api_key': 'x'}, tags=['ptssam', 'proposal_analysis']):
            graph.invoke({'api_key': 'sk-secret', 'results': []}, config={'run_name': 'proposal_analysis'})
        rows = self.steps("flow='analysis'")
        names = [r['step'] for r in rows]
        self.assertEqual(names.count('work'), 3)
        for expected in ('split', 'finalize', '__graph__'):
            self.assertIn(expected, names)
        self.assertTrue(all(r['project_id'] == 'p1' and r['status'] == 'OK' for r in rows))
        root = next(r for r in rows if r['step'] == '__graph__')
        self.assertEqual(root['kind'], 'graph')
        self.assertEqual(sorted(json.loads(next(r for r in rows if r['step'] == 'finalize')['input_json']).get('results', [])), [0, 2, 4])
        self.assertNotIn('sk-secret', json.dumps(rows))  # redacted
        self.assertTrue(all(r['latency_ms'] is not None for r in rows))

    def test_failed_branch_is_recorded_as_error_and_graph_still_raises(self):
        graph = _toy_graph(fail=True)
        with self.assertRaises(RuntimeError):
            with tracing.graph_context(metadata={'project_id': 'p2'}, tags=['proposal_analysis']):
                graph.invoke({'results': []})
        failed = self.steps("status='ERROR' AND project_id='p2'")
        self.assertTrue(any('boom in branch' in (r['error'] or '') for r in failed))

    def test_report_and_round_graphs_map_to_their_flows_and_unknown_tags_are_ignored(self):
        graph = _toy_graph()
        with tracing.graph_context(metadata={'round_id': 'r1', 'turn_id': 't1'}, tags=['ptssam', 'round_judge']):
            graph.invoke({'results': []})
        with tracing.graph_context(metadata={'round_id': 'r1'}, tags=['ptssam', 'round_report']):
            graph.invoke({'results': []})
        with tracing.graph_context(metadata={'round_id': 'r1'}, tags=['something_else']):
            graph.invoke({'results': []})
        self.assertEqual({r['flow'] for r in self.steps()}, {'round', 'report'})
        self.assertTrue(all(r['turn_id'] == 't1' for r in self.steps("flow='round'")))

    def test_switch_off(self):
        graph = _toy_graph()
        with patch.dict(os.environ, {'PTSSAM_FLOW_TRACE': 'off'}):
            with tracing.graph_context(metadata={'project_id': 'p3'}, tags=['proposal_analysis']):
                graph.invoke({'results': []})
        self.assertEqual(self.steps(), [])


def _toy_api() -> FastAPI:
    app = FastAPI()
    app.add_middleware(flow_trace.FlowTraceMiddleware)
    state = {'report_polls': 0}

    @app.post('/api/rounds/{rid}/answer')
    async def answer(rid: str, turn_id: str = Form(...), transcript: str = Form(''), audio: UploadFile = File(None)):
        data = await audio.read() if audio else b''
        return {'turn': {'turn_id': 't2', 'text': '다음 질문'}, 'judgment': None, 'got_bytes': len(data)}

    @app.post('/api/rounds/{rid}/return')
    async def back(rid: str, request: Request):
        await request.json()
        return {'turn': None}

    @app.post('/api/proposals')
    async def create(title: str = Form(...), rfp: UploadFile = File(...)):
        await rfp.read()
        return {'proposal': {'id': 'p9', 'status': 'ANALYZING'}}

    @app.post('/api/proposals/{pid}/rounds')
    async def start(pid: str):
        return {'round_id': 'r7', 'round_no': 1}

    @app.get('/api/rounds/{rid}/report')
    async def report(rid: str):
        from fastapi.responses import JSONResponse
        state['report_polls'] += 1
        return JSONResponse({'progress': 40}, status_code=202) if state['report_polls'] == 1 else {'indicators': {}}

    @app.post('/api/stt-benchmark/partial')
    async def partial(audio: UploadFile = File(...), language: str = Form(...)):
        await audio.read()
        return {'text': '부분 전사', 'seconds': 0.4}

    @app.post('/api/auth/login')
    async def login(request: Request):
        return {'ok': True}

    @app.get('/api/proposals')
    async def listing():
        return {'proposals': []}

    return app


class MiddlewareTest(FlowBase):
    def test_records_selected_calls_with_payloads_and_ids_but_never_file_bytes_or_secrets(self):
        client = TestClient(_toy_api())
        client.post('/api/proposals', data={'title': '제안서 A'}, files={'rfp': ('rfp.pdf', b'%PDF-' + b'x' * 5000, 'application/pdf')})
        client.post('/api/proposals/p9/rounds')
        client.post('/api/rounds/r7/answer', data={'turn_id': 't1', 'transcript': '네 답변입니다'},
                    files={'audio': ('a.webm', b'\x1a\x45' * 3000, 'audio/webm')})
        client.post('/api/rounds/r7/return', json={'choice': 'next', 'api_key': 'sk-leak', 'password': 'pw'})
        client.get('/api/rounds/r7/report')   # 202 polling: skipped
        client.get('/api/rounds/r7/report')   # final: recorded
        client.post('/api/stt-benchmark/partial', data={'language': 'ko'}, files={'audio': ('p.webm', b'1' * 100, 'audio/webm')})
        client.post('/api/auth/login', json={'email': 'a@b.c', 'password': PASSWORD})   # never recorded
        client.get('/api/proposals')                                                      # polling read: never recorded
        rows = self.steps()
        labels = [(r['flow'], r['step']) for r in rows]
        self.assertEqual(labels, [('analysis', '제안서 등록 (업로드 + 분석 시작)'), ('round', '회차 시작'),
                                  ('round', '답변 제출 (다음 질문 즉시 반환)'), ('round', '끼어들기 뒤 복귀 선택'),
                                  ('report', '보고서 조회'), ('voice', '실시간 부분 전사')])
        create, start, answer, back, report, partial = rows
        self.assertEqual(create['project_id'], 'p9')                      # id taken from the response
        self.assertEqual(start['round_id'], 'r7')
        self.assertEqual(start['project_id'], 'p9')
        self.assertEqual(answer['round_id'], 'r7')
        body = json.loads(create['input_json'])['body']
        self.assertEqual(body['fields']['title'], '제안서 A')
        self.assertEqual(body['files'], [{'field': 'rfp', 'filename': 'rfp.pdf'}])
        a_in = json.loads(answer['input_json'])['body']
        self.assertEqual(a_in['fields'], {'turn_id': 't1', 'transcript': '네 답변입니다'})
        self.assertEqual(a_in['files'][0]['filename'], 'a.webm')
        a_out = json.loads(answer['output_json'])
        self.assertEqual(a_out['status'], 200)
        self.assertEqual(a_out['body']['turn']['turn_id'], 't2')
        self.assertIsNone(a_out['body']['judgment'])
        self.assertEqual(a_out['body']['got_bytes'], 6000)               # the app got the bytes; the log did not keep them
        dump = json.dumps(rows, ensure_ascii=False)
        self.assertNotIn('sk-leak', dump)
        self.assertNotIn('%PDF', dump)
        back_in = json.loads(back['input_json'])['body']
        self.assertEqual(back_in['choice'], 'next')
        self.assertEqual(back_in['api_key'], '<redacted>')
        self.assertEqual(back_in['password'], '<redacted>')
        self.assertEqual(json.loads(partial['output_json'])['body']['text'], '부분 전사')
        self.assertTrue(all(r['latency_ms'] is not None and r['status'] == 'OK' for r in rows))

    def test_error_responses_are_marked_error(self):
        app = _toy_api()
        client = TestClient(app, raise_server_exceptions=False)
        client.post('/api/rounds/r7/answer', data={})   # missing form field -> 422
        row = self.steps()[-1]
        self.assertEqual(row['status'], 'ERROR')
        self.assertEqual(json.loads(row['output_json'])['status'], 422)

    def test_classify(self):
        c = flow_trace.classify
        self.assertEqual(c('POST', '/api/rounds/abc/interrupt-check')[0], 'round')
        self.assertEqual(c('POST', '/api/stt-benchmark/turn-decision')[0], 'voice')
        self.assertEqual(c('GET', '/api/proposals/p/evidence')[0], 'analysis')
        for method, path in (('GET', '/api/rounds/abc'), ('GET', '/api/proposals'), ('GET', '/api/proposals/p'),
                             ('POST', '/api/auth/login'), ('GET', '/api/admin/overview'), ('GET', '/ai-lab')):
            self.assertIsNone(c(method, path), path)


class AdminFlowApiTest(FlowBase):
    def setUp(self):
        super().setUp()
        lab_admin.create_user('admin@example.com', 'ADMIN', PASSWORD)
        app = FastAPI()
        app.middleware('http')(lab_auth.auth_middleware)
        app.include_router(lab_auth.router)
        app.include_router(lab_admin.router)
        self.admin, self.user = TestClient(app), TestClient(app)
        self.admin.post('/api/auth/login', json={'email': 'admin@example.com', 'password': PASSWORD})
        self.user.post('/api/auth/register', json={'email': 'user@example.com', 'password': PASSWORD})
        with closing(ai_log.connect()) as db, db:
            self.owner = db.execute("SELECT id FROM lab_users WHERE email='user@example.com'").fetchone()[0]
        lab_store.seed_project('p1', title='MBTA', owner_id=self.owner, analysis={})
        lab_store.PROJECTS.set(lab_store.key('p1'), analysis_started_at='2026-11-10T01:00:00.000Z')
        state = {'kind': 'round', 'round_no': 2, 'status': 'REPORTED', 'started_at': '2026-11-10T02:00:00+00:00',
                 'ended_at': '2026-11-10T02:10:00+00:00'}
        self.put_session('r1', state)

    def put_session(self, session_id, state, updated_at=None):
        now = lab_store._ts()
        lab_store.SESSIONS.put(lab_store.key(session_id), {'id': session_id, 'project_id': 'p1', 'owner_id': self.owner,
                                                          'state': state, 'created_at': now, 'updated_at': updated_at or now,
                                                          'seq': lab_store.now_seq()})

    def seed_round(self):
        flow_trace.record_step(flow='round', kind='http', step='답변 제출 (다음 질문 즉시 반환)', latency_ms=12,
                               input={'body': {'transcript': '답'}}, output={'status': 200}, round_id='r1',
                               started_at='2026-11-10T02:01:00.000Z')
        flow_trace.record_step(flow='round', kind='graph_node', step='answer_judgment', latency_ms=2500,
                               input={'turn_id': 't1'}, output={'status': 'incomplete'}, round_id='r1', turn_id='t1',
                               started_at='2026-11-10T02:01:01.000Z')
        flow_trace.record_step(flow='round', kind='graph_node', step='followup_generation', status='ERROR', latency_ms=800,
                               error='RuntimeError: x', round_id='r1', turn_id='t1', started_at='2026-11-10T02:01:04.000Z')
        flow_trace.record_step(flow='voice', kind='voice', step='실시간 부분 전사', latency_ms=300, user_id=self.owner,
                               output={'status': 200, 'body': {'text': '부분'}}, started_at='2026-11-10T02:05:00.000Z')
        flow_trace.record_step(flow='voice', kind='voice', step='실시간 부분 전사', latency_ms=300, user_id='someone-else',
                               started_at='2026-11-10T02:05:01.000Z')
        flow_trace.record_step(flow='voice', kind='voice', step='실시간 부분 전사', latency_ms=300, user_id=self.owner,
                               started_at='2026-11-10T03:30:00.000Z')   # outside the round window
        # AI call that ended inside the judgment node window
        with closing(ai_log.connect()) as db, db:
            for created, task, turn in (('2026-11-10T02:01:03.200Z', 'session_updates', 't1'),
                                        ('2026-11-10T02:09:00.000Z', 'session_updates', 't9')):
                db.execute("INSERT INTO lab_ai_logs(created_at,task,model,status,latency_ms,round_id,turn_id,purpose,response_json,"
                           "input_tokens,output_tokens) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (created, task, 'gpt-6-luna', 'OK', 2400, 'r1', turn, 'answer_judgment', '{"status":"incomplete"}', 100, 20))

    def test_endpoints_are_admin_only(self):
        for path in ('/api/admin/flow-spec', '/api/admin/flows', '/api/admin/flows/round/r1', '/api/admin/rounds/r1/queue'):
            self.assertEqual(self.user.get(path).status_code, 403, path)
            self.assertEqual(TestClient(self.admin.app).get(path).status_code, 401, path)
            self.assertEqual(self.admin.get(path).status_code, 200 if 'flows/round/r1' not in path else 200, path)

    def test_spec_covers_all_flows_and_every_step_has_inputs_and_outputs(self):
        spec = self.admin.get('/api/admin/flow-spec').json()['flows']
        self.assertEqual([f['key'] for f in spec], ['analysis', 'round', 'report'])
        for flow in spec:
            keys = [s['key'] for s in flow['steps']]
            self.assertEqual(len(keys), len(set(keys)))
            for step in flow['steps']:
                self.assertTrue(step['inputs'] and step['outputs'] and step['label'] and step['description'], step['key'])
        # step keys match what the graphs and middleware actually record
        report_keys = {s['key'] for s in next(f for f in spec if f['key'] == 'report')['steps']}
        self.assertTrue({'prepare', 'question:judge_scoring', 'aggregate', 'save'} <= report_keys)

    def test_run_lists_and_counts(self):
        self.seed_round()
        flow_trace.record_step(flow='analysis', kind='graph_node', step='document_parse', latency_ms=50, project_id='p1',
                               started_at='2026-11-10T01:00:01.000Z')
        analysis = self.admin.get('/api/admin/flows?kind=analysis').json()['runs']
        self.assertEqual([(r['run_id'], r['title'], r['step_count']) for r in analysis], [('p1', 'MBTA', 1)])
        self.assertEqual(analysis[0]['owner_email'], 'user@example.com')
        rounds = self.admin.get('/api/admin/flows?kind=round').json()['runs']
        self.assertEqual(len(rounds), 1)
        run = rounds[0]
        self.assertEqual((run['title'], run['status'], run['duration_ms']), ('MBTA · 2회차', 'REPORTED', 600_000))
        self.assertEqual(run['step_count'], 4)          # 3 round steps + 1 voice step inside the window and owned by the user
        self.assertEqual(run['ai_call_count'], 2)
        self.assertEqual(run['error_count'], 1)
        self.assertEqual(self.admin.get('/api/admin/flows?kind=bogus').status_code, 422)

    def test_timeline_merges_steps_voice_and_nests_ai_calls(self):
        self.seed_round()
        data = self.admin.get('/api/admin/flows/round/r1').json()
        self.assertEqual(data['run']['run_id'], 'r1')
        steps = data['steps']
        self.assertEqual([s['step'] for s in steps], ['답변 제출 (다음 질문 즉시 반환)', 'answer_judgment', 'followup_generation', '실시간 부분 전사'])
        self.assertEqual(steps[0]['input'], {'body': {'transcript': '답'}})
        self.assertEqual(steps[1]['label'], '답변 판정')
        self.assertEqual(steps[2]['status'], 'ERROR')
        self.assertEqual(steps[2]['error'], 'RuntimeError: x')
        self.assertEqual([c['task'] for c in steps[1]['ai_calls']], ['session_updates'])   # nested under the judgment node
        self.assertEqual(steps[1]['ai_calls'][0]['preview'], '{"status":"incomplete"}')
        self.assertEqual(len(data['unassigned_ai']), 1)                                    # t9 matches no node
        self.assertEqual(steps[3]['flow'], 'voice')
        self.assertEqual(self.admin.get('/api/admin/flows/round/nope').status_code, 404)

    def test_ai_calls_attach_to_the_node_that_contains_the_whole_call_and_fits_best(self):
        # two parallel branches of the same node, plus a tiny node right after them
        flow_trace.record_step(flow='report', kind='graph_node', step='question:judge_scoring', latency_ms=7000, round_id='r1',
                               started_at='2026-11-10T02:20:00.000Z')
        flow_trace.record_step(flow='report', kind='graph_node', step='question:judge_scoring', latency_ms=3000, round_id='r1',
                               started_at='2026-11-10T02:20:01.000Z')
        flow_trace.record_step(flow='report', kind='graph_node', step='aggregate', latency_ms=3, round_id='r1',
                               started_at='2026-11-10T02:20:06.900Z')
        with closing(ai_log.connect()) as db, db:
            for created, latency in (('2026-11-10T02:20:06.950Z', 6900),   # fits the 7s branch only
                                     ('2026-11-10T02:20:03.900Z', 2800),   # fits the 3s branch better than the 7s one
                                     ('2026-11-10T02:20:06.905Z', 5000)):  # too long for the 3ms node it ends inside
                db.execute("INSERT INTO lab_ai_logs(created_at,task,model,status,latency_ms,round_id,purpose) VALUES (?,?,?,?,?,?,?)",
                           (created, 'judge_evaluation', 'gpt-6.1-terra', 'OK', latency, 'r1', 'judge_scoring'))
        steps = self.admin.get('/api/admin/flows/report/r1').json()['steps']
        by = {(s['step'], s['latency_ms']): [c['latency_ms'] for c in s['ai_calls']] for s in steps}
        self.assertEqual(by[('question:judge_scoring', 7000)], [5000, 6900])   # time order (by finish)
        self.assertEqual(by[('question:judge_scoring', 3000)], [2800])
        self.assertEqual(by[('aggregate', 3)], [])
        labels = {s['step']: s['label'] for s in steps}
        self.assertEqual(labels['question:judge_scoring'], '위원 5명 채점')

    def test_naive_sqlite_timestamps_are_utc_and_durations_are_never_negative(self):
        # CURRENT_TIMESTAMP style values carry no zone; they must not be read as local time (KST).
        with patch.dict(os.environ, {'TZ': 'Asia/Seoul'}):
            time.tzset()
            try:
                parsed = flow_trace._parse_ts('2026-11-10 04:52:19')
                self.assertEqual(parsed.isoformat(), '2026-11-10T04:52:19+00:00')
                self.assertEqual(flow_trace._parse_ts('2026-11-10T04:52:19.123Z').isoformat(), '2026-11-10T04:52:19.123000+00:00')
                state = {'kind': 'round', 'round_no': 3, 'status': 'REPORTED', 'started_at': '2026-11-10T04:51:32+00:00'}
                self.put_session('rz', state, updated_at='2026-11-10 04:52:19')
                run = next(r for r in self.admin.get('/api/admin/flows?kind=report').json()['runs'] if r['run_id'] == 'rz')
                self.assertEqual(run['duration_ms'], 47_000)
            finally:
                pass
        time.tzset()

    def test_queue_state_from_the_memory_store(self):
        store = question_store.open_question_store()
        store.load('r1', [{'id': f'q{i}', 'question_text': f'질문 {i}', 'criterion_key': f'기준/{i}', 'asker': 'J1',
                           'priority': 1, 'origin': 'POOL', 'queue_score': 1_000_000 + i} for i in range(20)])
        first = store.pop_next('r1')
        store.record_failure('r1', '기준/3', 2)
        data = self.admin.get('/api/admin/rounds/r1/queue').json()
        self.assertTrue(data['available'])
        self.assertEqual(data['counts']['total'], 20)
        self.assertEqual(data['counts']['asked'], 1)
        self.assertEqual(data['counts']['pending'], 19)
        self.assertEqual(data['failures'], {'기준/3': 2})
        self.assertEqual(len(data['next']), 15)
        self.assertNotIn(first['id'], [q['id'] for q in data['next']])
        self.assertNotIn('q3', [q['id'] for q in data['next']])       # blocked by the 2-failure rule
        self.assertEqual(data['next'][0]['question_text'], '질문 1')
        gone = self.admin.get('/api/admin/rounds/unknown/queue').json()
        self.assertFalse(gone['available'])
        self.assertIn('질문 세트', gone['reason'])

    def test_queue_state_reports_an_unreachable_store_without_failing(self):
        with patch.dict(os.environ, {'PTSSAM_QUESTION_STORE': 'bogus'}):
            data = self.admin.get('/api/admin/rounds/r1/queue').json()
        self.assertFalse(data['available'])
        self.assertTrue(data['reason'])


if __name__ == '__main__':
    unittest.main()
