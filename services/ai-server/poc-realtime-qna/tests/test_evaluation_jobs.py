"""P-07 평가 작업(/internal/evaluation-jobs) — fakes only (no network, no paid calls)."""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import be_chunk_search, be_contract, be_registry, evaluation_jobs as E, round_reports, rounds
from tests import test_agent_pipeline as AP
from tests import test_rounds as T

BE_SESSION = '123'


def job_body(job_id='c3d2a1b0-0000-4000-8000-000000000001', attempt=1, session=BE_SESSION, **extra):
    return {'jobId': job_id, 'attemptNo': attempt, 'sessionId': session, 'projectId': '42', 'mode': 'REAL',
            'personaSetId': '7', 'participantPersonaIds': ['311', '312', '313', '314', '315'],
            'endedAt': '2026-11-27T05:20:00Z', **extra}


class _Base(unittest.TestCase):
    setUp_base = T.RoundApiTest.setUp
    tearDown_base = T.RoundApiTest.tearDown
    fake_tts = T.RoundApiTest.fake_tts
    settle = T.RoundApiTest.settle
    make_project = T.RoundApiTest.make_project
    start = T.RoundApiTest.start
    answer = T.RoundApiTest.answer

    def setUp(self):
        self.setUp_base()
        self.posted: list[tuple[str, dict, dict]] = []
        self.post_code = 204
        self.spawned: list[tuple[str, int]] = []
        self.sync = True

        def poster(url, body, headers):
            self.posted.append((url, body, headers))
            return self.post_code

        def spawn(job_id, attempt):
            self.spawned.append((job_id, attempt))
            if self.sync:
                E.run_job(job_id, attempt)

        for p in (patch.object(E, 'poster', poster), patch.object(E, '_spawn', spawn),
                  patch.object(E, 'sleep', lambda s: None),
                  patch.dict(os.environ, {'PTSSAM_BE_BASE_URL': 'http://be.test', 'PTSSAM_BE_CALLBACK_TOKEN': 'cb',
                                          'PTSSAM_INTERNAL_TOKEN': '', 'PTSSAM_EVAL_POLL_SEC': '0.01'})):
            p.start()
            self.patches.append(p)
        app = FastAPI()
        app.include_router(E.router)
        self.c = TestClient(app)

    def tearDown(self):
        self.c.close()
        self.tearDown_base()

    def link(self, rid):
        be_registry.link_session(BE_SESSION, rid, self.project_id, 'REAL')
        be_registry.link_project('42', self.project_id, {'101': 'file-rfp'})
        for pid, judge in zip(('311', '312', '313', '314', '315'), ('J5', 'J2', 'J3', 'J4', 'J1')):
            be_registry.link_persona(pid, self.project_id, judge)

    def play(self, n=3):
        started = self.start()
        rid, turn = started['round_id'], started['turn']
        for _ in range(n):
            body = self.answer(rid, turn['turn_id'])
            self.settle()
            turn = body['turn']
            if turn is None:
                break
        self.link(rid)
        return rid

    def result_body(self):
        self.assertTrue(self.posted, 'no callback was sent')
        url, body, headers = self.posted[-1]
        self.assertEqual(url, 'http://be.test/api/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001/result')
        self.assertEqual(headers, {'Authorization': 'Bearer cb'})
        return body


class EvaluationJobTest(_Base):
    def test_success_grades_follow_judgments_and_pass_contract(self):
        T.FakeGateway.dynamic_count = 0
        T.FakeGateway.status_by_question = {'q1': 'complete', 'q2': 'unclassified', 'q3': 'incomplete',
                                            'q4': 'unclassified', 'q5': 'incomplete'}
        rid = self.play(3)
        response = self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()['status'], 'QUEUED')
        result = self.result_body()
        self.assertEqual(be_contract.validate('evaluationJobResult', result), [])
        self.assertEqual((result['status'], result['reportVersion']), ('SUCCEEDED', 'ptssam.report/v1'))
        state = rounds.get_round(rid, None)['state']
        by_qid = {t['question_id']: t['judgment'] for t in state['turns'] if t.get('judgment')}
        expected = {'complete': 'BLUE', 'unclassified': 'YELLOW', 'incomplete': 'RED'}
        report = result['report']
        self.assertEqual(len(report['questions']), len(by_qid))
        grades = set()
        for q in report['questions']:
            qid = next(k for k in by_qid if be_contract.question_ref({'id': k}) == q['questionRef'])
            self.assertEqual(q['grade'], expected[by_qid[qid]['status']], qid)
            grades.add(q['grade'])
            self.assertIn(q['askedByPersonaId'], (311, 312, 313, 314, 315))
            self.assertTrue(q['turns'] and q['turns'][0]['kind'] == 'MAIN')
            self.assertIn('ACCURACY', q['scores'])
        self.assertEqual(grades, {'BLUE', 'YELLOW', 'RED'})
        self.assertEqual(report['sessionId'], BE_SESSION)
        self.assertEqual(set(report['summary']), {'ACCURACY', 'LOGIC', 'PERSUASIVENESS', 'ATTITUDE'})
        status = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001?attemptNo=1').json()
        self.assertEqual(status['status'], 'SUCCEEDED')
        self.assertEqual(status['progress']['done'], status['progress']['total'])
        self.assertEqual(status['report']['questions'], report['questions'])
        self.assertIsNotNone(status['heartbeatAt'])
        self.assertEqual(E._get('c3d2a1b0-0000-4000-8000-000000000001')['callback_status'], 'DELIVERED')

    def _start_answered_round(self, *, text='실제 운영 목표는 37명입니다.'):
        started = self.start()
        rid, turn = started['round_id'], started['turn']
        self.answer(rid, turn['turn_id'], text=text)
        self.settle()
        self.link(rid)
        return rid

    def _evaluate_with_be_chunks(self, *, index_status='READY', http_status=200, attempt=1, leading_chunks=(),
                                 sentences=('실제 운영 목표는 37명입니다.',), claim_plan=None, include_chunks=True):
        original = '실제 운영 목표는 37명입니다.'
        context = '검색용 제목 999명\n'
        requests = []

        def respond(request):
            self.assertEqual(str(request.url), 'http://be.test/api/internal/project/42/chunks/search')
            self.assertEqual(request.headers['authorization'], 'Bearer cb')
            payload = json.loads(request.content)
            self.assertEqual(payload, {'sessionId': BE_SESSION, 'model': 'BAAI/bge-m3',
                                       'queryEmbedding': [1.0] + [0.0] * 1023, 'topK': 5})
            requests.append(payload)
            if http_status != 200:
                return httpx.Response(http_status)
            chunks = [*leading_chunks, {
                'chunkId': '928:e00002#0', 'fileId': '928', 'fileType': 'RFP',
                'text': context + original, 'sectionPath': ['운영 목표'],
                'sourceRefs': [{'elementId': 'e00002', 'loc': {'page': 12, 'bbox': [1, 2, 3, 4]},
                                'textRange': {'start': len(context), 'end': len(context + original)}}],
            }] if include_chunks and index_status in ('READY', 'PARTIAL') else []
            data = {'indexStatus': index_status, 'chunks': chunks}
            if index_status == 'PARTIAL':
                data['failedFileIds'] = ['929']
                data['fileErrors'] = [{'fileId': '929', 'errorCode': 'EMBEDDING_ARTIFACT_NOT_FOUND'}]
            return httpx.Response(200, json={'data': data})

        queries = []

        def embed(texts):
            queries.extend(texts)
            return [SimpleNamespace(vector=[1.0] + [0.0] * 1023)]

        def claims(payload):
            [sentence] = payload['sentences']
            [ref] = [candidate for candidate in sentence['evidence'] if candidate['source_type'] == 'RFP']
            self.assertLessEqual(len(sentence['evidence']), 5)
            self.assertEqual(ref['quote'], original)
            return [{'sentence_index': sentence['index'], 'claim': original, 'verdict': 'SUPPORTED',
                     'reason': '제출 RFP의 운영 목표와 일치', 'evidence_index': ref['n']}]

        T.FakeGateway.requests.clear()
        T.FakeGateway.claim_plan = claim_plan or claims
        model = SimpleNamespace(model_id='BAAI/bge-m3', embed=embed)
        client_factory = httpx.Client
        with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': 'true',
                                        'DOCUMENT_JOB_CALLBACK_TOKEN': 'cb',
                                        'PTSSAM_AGENT_CLAIM_CHECK': 'true'}), \
                patch.object(be_chunk_search.httpx, 'Client',
                             side_effect=lambda **options: client_factory(
                                 transport=httpx.MockTransport(respond), **options)), \
                patch.object(be_chunk_search, 'query_embedding_provider', return_value=model):
            response = self.c.post('/internal/evaluation-jobs', json=job_body(attempt=attempt))
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(len(requests), len(sentences))
        self.assertEqual(queries, list(sentences))
        result = self.result_body()
        self.assertEqual((result['status'], result['attemptNo']), ('SUCCEEDED', attempt), result)
        self.assertEqual(be_contract.validate('evaluationJobResult', result), [])
        [question] = result['report']['questions']
        scoring = [payload for name, _, payload in T.FakeGateway.requests if name == 'ptssam_round_judge_scores']
        self.assertTrue(scoring)
        return question, scoring

    def _assert_be_accuracy_evidence(self, **options):
        question, scoring = self._evaluate_with_be_chunks(**options)
        [claim] = question['claimChecks']
        self.assertEqual(claim['verdict'], 'SUPPORTED')
        self.assertEqual(
            {key: claim['evidence'][key] for key in ('fileId', 'elementId', 'page', 'bbox', 'quote')},
            {'fileId': '928', 'elementId': 'e00002', 'page': 12, 'bbox': [1, 2, 3, 4],
             'quote': '실제 운영 목표는 37명입니다.'})
        self.assertIn('ACCURACY', question['scores'])
        self.assertTrue(all(payload['claim_checks'][0]['evidence']['quote'] == claim['evidence']['quote']
                            for payload in scoring))

    def test_worker_passes_session_scoped_be_chunks_to_accuracy_scoring_and_callback(self):
        """신규 평가의 사실 확인, 점수 입력과 결과 콜백에 같은 실제 출처를 남긴다."""
        self._start_answered_round()
        self._assert_be_accuracy_evidence()

    def test_worker_rechecks_legacy_cached_report_against_be_chunks(self):
        """로컬에서 먼저 저장된 보고서가 있어도 BE 근거를 적용해 다시 채점한다."""
        rid = self._start_answered_round()
        rounds.end_round(rid, self.owner, duration_sec=30, reason='session_ended')
        self.assertIsNotNone(round_reports.load_report(rid))
        self._assert_be_accuracy_evidence()

    def _assert_retry_searches_again(self, **first_search):
        rid = self._start_answered_round()
        question, scoring = self._evaluate_with_be_chunks(**first_search)
        self.assertEqual(question['claimChecks'], [])
        self.assertTrue(all(payload['claim_checks'] == [] for payload in scoring))
        self.assertNotIn('claim_evidence_source', round_reports.load_report(rid))
        self._assert_be_accuracy_evidence(attempt=2)

    def test_worker_requeries_in_next_attempt_when_index_was_pending(self):
        """적재 대기였던 보고서는 현재 시도를 끝내고 다음 시도에서 다시 조회한다."""
        self._assert_retry_searches_again(index_status='PENDING')

    def test_worker_requeries_in_next_attempt_when_be_search_failed(self):
        """첫 검색이 HTTP 503이어도 준비된 다음 시도에서 사실 확인 근거를 얻는다."""
        self._assert_retry_searches_again(http_status=503)

    def test_worker_keeps_rfp_evidence_when_a_ppt_chunk_has_many_references(self):
        """상위 PPT 청크에 인용이 여섯 개여도 뒤쪽 RFP의 근거가 채점에 들어간다."""
        text = '\n'.join(f'발표 근거 {index}' for index in range(6))
        refs = []
        start = 0
        for index, line in enumerate(text.splitlines()):
            refs.append({'elementId': f'e{index:05d}', 'loc': {'slide': 3},
                         'textRange': {'start': start, 'end': start + len(line)}})
            start += len(line) + 1
        ppt = {'chunkId': '927:e00000#0', 'fileId': '927', 'fileType': 'ADDITIONAL',
               'text': text, 'sectionPath': ['발표'], 'sourceRefs': refs}
        self._start_answered_round()
        self._assert_be_accuracy_evidence(leading_chunks=[ppt])

    def test_worker_scores_with_ready_rfp_when_another_rfp_index_failed(self):
        """부분 성공이면 실패한 RFP를 빼고 정상 RFP의 인용으로 정확성을 평가한다."""
        self._start_answered_round()
        self._assert_be_accuracy_evidence(index_status='PARTIAL')

    def test_partial_search_defers_unverified_claim_but_keeps_supported_and_contradicted(self):
        """같은 답변에서도 확인된 두 판정은 유지하고 누락한 근거만 확인 보류한다."""
        sentences = ('실제 운영 목표는 37명입니다.', '실제 운영 목표는 43명입니다.',
                     '추가 운영 기간은 20일입니다.', '추가 강사는 12명입니다.')
        self._start_answered_round(text=' '.join(sentences))

        def claims(payload):
            verdicts = ('SUPPORTED', 'CONTRADICTED', 'NOT_FOUND', 'NOT_FOUND')
            return [{'sentence_index': index if index < 3 else len(sentences), 'claim': text,
                     'verdict': verdict, 'reason': '추가 20일과 12명은 근거 없음',
                     'evidence_index': 0 if index < 2 else -1}
                    for index, (text, verdict) in enumerate(zip(sentences, verdicts, strict=True))]

        def isolated_accuracy(_gateway, payload, _schema):
            self.assertEqual([item['verdict'] for item in payload['claim_checks']], ['SUPPORTED', 'CONTRADICTED'])
            self.assertNotIn('dialogue', payload)
            self.assertTrue(all('reason' not in item for item in payload['claim_checks']))
            self.assertNotIn('20일', json.dumps(payload, ensure_ascii=False))
            self.assertNotIn('12명', json.dumps(payload, ensure_ascii=False))
            return {'accuracy': {'applicable': True, 'score': 4, 'reason': '원문의 목표는 37명입니다.'}}

        # 전체 답변 채점 결과가 보류 주장까지 감점한 상황을 모의한다.
        T.FakeGateway.scores = {'accuracy': 1}
        with patch.object(T.FakeGateway, '_ptssam_round_partial_accuracy', isolated_accuracy, create=True):
            question, scoring = self._evaluate_with_be_chunks(index_status='PARTIAL', sentences=sentences, claim_plan=claims)
        supported, contradicted, *deferred = question['claimChecks']
        self.assertEqual([item['verdict'] for item in question['claimChecks']],
                         ['SUPPORTED', 'CONTRADICTED', 'UNCLEAR', 'UNCLEAR'])
        self.assertEqual([item['claim'] for item in deferred], list(sentences[2:]))
        self.assertEqual([item['evidence']['fileId'] for item in (supported, contradicted)], ['928', '928'])
        self.assertTrue(all(item['evidence'] is None for item in deferred))
        self.assertTrue(all(item['reason'] == round_reports.PARTIAL_CLAIM_REASON for item in deferred))
        self.assertEqual(question['scores']['ACCURACY']['value'], 4)
        self.assertNotIn(1, question['scores']['ACCURACY']['byPersona'].values())
        for payload in scoring:
            self.assertEqual([item['verdict'] for item in payload['claim_checks']],
                             ['SUPPORTED', 'CONTRADICTED', 'UNCLEAR', 'UNCLEAR'])
            self.assertNotIn('partial_unverified', payload['claim_checks'][0])
            self.assertNotIn('partial_unverified', payload['claim_checks'][1])
            self.assertTrue(all(item['partial_unverified'] is True for item in payload['claim_checks'][2:]))
        prompts = [prompt for name, prompt, _ in T.FakeGateway.requests if name == 'ptssam_round_judge_scores']
        self.assertTrue(all('이 주장을 정확성 감점이나 근거 부족 사유에서 제외하십시오' in prompt for prompt in prompts))

    def test_partial_search_without_evidence_excludes_accuracy_score(self):
        """모든 근거가 보류되면 모형이 정확성 점수를 내도 결과에는 집계하지 않는다."""
        self._start_answered_round()
        T.FakeGateway.scores = {'accuracy': 1}

        def claims(payload):
            [sentence] = payload['sentences']
            self.assertEqual(sentence['evidence'], [])
            return [{'sentence_index': 0, 'claim': sentence['text'], 'verdict': 'NOT_FOUND',
                     'reason': '근거 없음', 'evidence_index': -1}]

        question, _ = self._evaluate_with_be_chunks(index_status='PARTIAL', claim_plan=claims, include_chunks=False)
        [deferred] = question['claimChecks']
        self.assertEqual(deferred['verdict'], 'UNCLEAR')
        self.assertIn('LOGIC', question['scores'])
        self.assertNotIn('ACCURACY', question['scores'])
        self.assertNotIn('ACCURACY', self.result_body()['report']['summary'])

    def test_partial_search_rejects_out_of_range_claim_without_deduction(self):
        """존재하지 않는 문장 번호의 감점 판정은 버리고 실제 문장을 확인 보류한다."""
        self._start_answered_round()
        T.FakeGateway.scores = {'accuracy': 1}

        def claims(payload):
            return [{'sentence_index': 1, 'claim': '존재하지 않는 주장', 'verdict': 'NOT_FOUND',
                     'reason': '모형 판정', 'evidence_index': -1}]

        question, _ = self._evaluate_with_be_chunks(index_status='PARTIAL', claim_plan=claims)
        [deferred] = question['claimChecks']
        self.assertEqual((deferred['claim'], deferred['verdict']), ('실제 운영 목표는 37명입니다.', 'UNCLEAR'))
        self.assertNotIn('ACCURACY', question['scores'])

    def test_complete_search_keeps_not_found_verdict(self):
        """READY 검색에서 원문 근거를 못 찾은 판정은 기존 채점 규칙을 유지한다."""
        self._start_answered_round()

        def claims(payload):
            [sentence] = payload['sentences']
            return [{'sentence_index': 0, 'claim': sentence['text'], 'verdict': 'NOT_FOUND',
                     'reason': '근거 없음', 'evidence_index': -1}]

        question, scoring = self._evaluate_with_be_chunks(claim_plan=claims)
        [claim] = question['claimChecks']
        self.assertEqual(claim['verdict'], 'NOT_FOUND')
        self.assertIn('ACCURACY', question['scores'])
        self.assertTrue(all('partial_unverified' not in payload['claim_checks'][0] for payload in scoring))

    def test_idempotency_rules(self):
        self.sync = False
        self.assertEqual(self.c.post('/internal/evaluation-jobs', json=job_body()).status_code, 202)
        again = self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual((again.status_code, again.json()['status']), (202, 'QUEUED'))
        self.assertEqual(len(self.spawned), 1)                                    # same body: no re-run
        conflict = self.c.post('/internal/evaluation-jobs', json=job_body(mode='PRACTICE'))
        self.assertEqual((conflict.status_code, conflict.json()['error']['code']), (409, 'JOB_ID_CONFLICT'))
        newer = self.c.post('/internal/evaluation-jobs', json=job_body(attempt=2, mode='PRACTICE'))
        self.assertEqual(newer.status_code, 202)
        self.assertEqual(self.spawned[-1][1], 2)
        self.assertEqual(self.c.post('/internal/evaluation-jobs', json=job_body(attempt=1)).status_code, 409)
        bad = self.c.post('/internal/evaluation-jobs', json={'jobId': 'x'})
        self.assertEqual((bad.status_code, bad.json()['error']['code']), (422, 'INVALID_REQUEST'))
        self.assertEqual(self.c.post('/internal/evaluation-jobs', content=b'nope').status_code, 422)
        # the superseded attempt 1 never writes or calls back
        self.assertIsNone(E.run_job('c3d2a1b0-0000-4000-8000-000000000001', 1))
        self.assertEqual(self.posted, [])
        missing = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001?attemptNo=1')
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(self.c.get('/internal/evaluation-jobs/none').status_code, 404)

    def test_session_not_linked_fails(self):
        self.c.post('/internal/evaluation-jobs', json=job_body(session='999'))
        result = self.result_body()
        self.assertEqual((result['status'], result['errorCode']), ('FAILED', 'SESSION_RECORD_NOT_FOUND'))
        self.assertEqual(be_contract.validate('evaluationJobResult', result), [])

    def test_round_without_answers_fails(self):
        started = self.start()
        self.link(started['round_id'])
        self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual(self.result_body()['errorCode'], 'SESSION_RECORD_NOT_FOUND')

    def test_auth(self):
        with patch.dict(os.environ, {'PTSSAM_INTERNAL_TOKEN': 'secret'}):
            self.assertEqual(self.c.post('/internal/evaluation-jobs', json=job_body()).status_code, 401)
            self.assertEqual(self.c.get('/internal/evaluation-jobs/x').status_code, 401)
            self.sync = False
            ok = self.c.post('/internal/evaluation-jobs', json=job_body(), headers={'Authorization': 'Bearer secret'})
            self.assertEqual(ok.status_code, 202)

    def test_late_result_409_is_dropped_and_5xx_retried(self):
        self.post_code = 409
        self.c.post('/internal/evaluation-jobs', json=job_body(session='999'))
        self.assertEqual(len(self.posted), 1)
        self.assertEqual(E._get('c3d2a1b0-0000-4000-8000-000000000001')['callback_status'], 'DROPPED_409')
        self.posted.clear()
        self.post_code = 503
        self.c.post('/internal/evaluation-jobs', json=job_body(attempt=2, session='999'))
        self.assertEqual(len(self.posted), 4)                                       # 1 + 3 retries
        self.assertEqual(E._get('c3d2a1b0-0000-4000-8000-000000000001')['callback_status'], 'FAILED_503')

    def test_heartbeat_and_progress_while_running(self):
        T.FakeGateway.dynamic_count = 0
        rid = self.play(1)
        gate = threading.Event()
        real = E._round_report

        def slow(round_id, deadline, progress):
            progress(0, 1, 62)
            gate.wait(5)
            return real(round_id, deadline, progress)

        self.sync = False
        with patch.dict(os.environ, {'PTSSAM_EVAL_HEARTBEAT_SEC': '0.05'}), patch.object(E, '_round_report', slow):
            self.c.post('/internal/evaluation-jobs', json=job_body())
            worker = threading.Thread(target=E.run_job, args=self.spawned[-1])
            worker.start()
            time.sleep(0.3)
            running = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001').json()
            self.assertEqual(running['status'], 'RUNNING')
            self.assertEqual(running['progress'], {'done': 0, 'total': 1, 'percent': 62})
            self.assertNotIn('report', running)
            first = running['heartbeatAt']
            time.sleep(1.1)
            later = self.c.get('/internal/evaluation-jobs/c3d2a1b0-0000-4000-8000-000000000001').json()['heartbeatAt']
            self.assertGreater(later, first)
            gate.set()
            worker.join(10)
        self.assertEqual(self.result_body()['status'], 'SUCCEEDED')
        self.assertEqual(rounds.get_round(rid, None)['state']['status'], 'REPORTED')
        self.assertEqual(E._get('c3d2a1b0-0000-4000-8000-000000000001')['progress_percent'], 100)

    def test_single_answer_passes_report_step_percent_before_completion(self):
        state = {'status': 'REPORTING', 'report_progress': 62,
                 'turns': [{'kind': 'QUESTION', 'question_id': 'q1', 'answer': {'transcript': '답변'}}]}
        row = {'project_id': 'p1', 'owner_id': None, 'state': state}
        completed = {**row, 'state': {**state, 'status': 'REPORTED'}}
        recorded = []
        with (
            patch.object(rounds, 'get_round', side_effect=[row, row, completed]),
            patch.object(round_reports, 'load_report', return_value={'summary': '완료'}),
            patch.object(E, 'poll_sec', return_value=0),
        ):
            E._round_report('r1', time.monotonic() + 5, lambda *values: recorded.append(values))
        self.assertEqual(recorded, [(0, 1, 62), (1, 1, 99)])

    def test_timeout(self):
        T.FakeGateway.dynamic_count = 0
        self.play(1)

        def never(round_id, deadline, progress):
            raise E._Failed('TIMEOUT')
        with patch.object(E, '_round_report', never):
            self.c.post('/internal/evaluation-jobs', json=job_body())
        self.assertEqual(self.result_body()['errorCode'], 'TIMEOUT')

    def test_self_evaluate(self):
        T.FakeGateway.dynamic_count = 0
        self.play(2)
        with patch.dict(os.environ, {'PTSSAM_EVAL_SELF_START': 'on'}):
            self.assertTrue(E.self_start_enabled())
        job_id = E.self_evaluate(BE_SESSION)
        self.assertIsNotNone(job_id)
        url, body, _ = self.posted[-1]
        self.assertTrue(url.endswith(f'/api/internal/evaluation-jobs/{job_id}/result'))
        self.assertEqual((body['attemptNo'], body['status']), (1, 'SUCCEEDED'))
        self.assertEqual(E._get(job_id)['self_started'], 1)
        self.assertIsNone(E.self_evaluate('no-such-session'))


class AgentFeedbackReportTest(_Base):
    """Agent pipeline: hold judgment carries question-update feedback → report answerFeedback."""

    def setUp(self):
        super().setUp()
        AP.UpdateGateway.update_status = 'hold'
        extra = patch.object(rounds, 'configured_gateway', AP.UpdateGateway)
        extra.start()
        self.patches.append(extra)
        self.project_id = self.make_project(AP.agent_analysis())

    def test_hold_feedback_in_report(self):
        self.play(1)
        self.c.post('/internal/evaluation-jobs', json=job_body())
        result = self.result_body()
        self.assertEqual(be_contract.validate('evaluationJobResult', result), [])
        held = [q for q in result['report']['questions'] if q['updateStatus'] == 'hold']
        self.assertTrue(held)
        self.assertEqual((held[0]['grade'], held[0]['resolution']), ('YELLOW', 'UNVERIFIABLE'))
        self.assertEqual(held[0]['answerFeedback']['weakLogic'], ['근거 없이 단정'])


if __name__ == '__main__':
    unittest.main()
