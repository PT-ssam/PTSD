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

from src.ai_eval import ai_log, flow_trace, lab_auth, lab_store, question_store, tracing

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


if __name__ == '__main__':
    unittest.main()
