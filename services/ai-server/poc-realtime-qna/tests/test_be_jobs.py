"""P-05 BE 연동 1: /internal/document-jobs + /internal/persona-generation-jobs (fakes only, no network)."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import be_chunk_search, be_contract, be_initial_drafts, be_jobs, be_registry, lab_auth, lab_store, proposals
from tests import test_proposals as P
from tests.test_agent_pipeline import AgentFakeGateway

_spec = importlib.util.spec_from_file_location(
    'contract_checks', Path(__file__).resolve().parents[1] / 'tools' / 'verify' / 'contract_checks.py')
CHECKS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CHECKS)

FIELDS = ('FINANCE', 'TECHNOLOGY', 'OPERATIONS', 'SECURITY', 'DOMAIN')


def persona_request(job='0b6c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10', attempt=1, project='42'):
    return {'jobId': job, 'attemptNo': attempt, 'projectId': project, 'personaSetId': '7',
            'files': [{'fileId': '101', 'fileType': 'RFP', 'storageKey': f'projects/{project}/files/101/source.md'},
                      {'fileId': '103', 'fileType': 'PROPOSAL', 'storageKey': f'projects/{project}/files/103/source.md'},
                      {'fileId': '104', 'fileType': 'EXPECTED_QA', 'storageKey': f'projects/{project}/files/104/source.md'}],
            'personas': [{'personaId': str(311 + n), 'name': f'위원{n}', 'position': 'PROFESSOR', 'field': field,
                          'specialty': None, 'gender': 'FEMALE' if n % 2 else 'MALE', 'affinity': 'CHALLENGING'}
                         for n, field in enumerate(FIELDS)]}


def document_request(job='5f0c8f0e-7d1a-4b55-9a7e-2a3f1c9b0d11', project='42', poc=None):
    body = {'jobId': job, 'projectId': project,
            'files': [{'fileId': '101', 'fileType': 'RFP', 'storageKey': f'projects/{project}/files/101/source.md'},
                      {'fileId': '103', 'fileType': 'PROPOSAL', 'storageKey': f'projects/{project}/files/103/source.md'},
                      {'fileId': '104', 'fileType': 'EXPECTED_QA', 'storageKey': f'projects/{project}/files/104/source.md'}]}
    if poc:
        body['pocProjectId'] = poc
    return body


class BeJobsBase(unittest.TestCase):
    """Shared fixture: temp lab DB, fake gateway/embeddings, fake BE poster (also used by test_be_initial_drafts)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {
            'PTSSAM_LAB_DB_PATH': str(root / 'lab.sqlite3'), 'PTSSAM_VECTOR_BACKEND': 'sqlite',
            'PTSSAM_VECTOR_DB_PATH': str(root / 'vectors.sqlite3'), 'PTSSAM_DATA_DIR': str(root / 'data'),
            'PTSSAM_QUESTION_PIPELINE': 'agents', 'PTSSAM_QUESTION_DEDUPE_THRESHOLD': 'off',
            'PTSSAM_BE_BASE_URL': 'http://be.test', 'PTSSAM_BE_CALLBACK_RETRIES': '2',
            'PTSSAM_BE_CHUNK_SEARCH_ENABLED': 'off',
            'DOCUMENT_JOB_DISPATCH_TOKEN': '', 'PTSSAM_INTERNAL_TOKEN': '', 'DOCUMENT_JOB_CALLBACK_TOKEN': '',
            'PTSSAM_BE_CALLBACK_TOKEN': 'cb-token', 'PTSSAM_BE_QUESTIONS_AS_OBJECTS': ''})
        self.env.start()
        self.gateway = AgentFakeGateway()
        self.posts: list[tuple[str, dict, dict]] = []
        self.statuses: list[int] = []
        self.deferred: list[tuple] = []
        self.defer = False

        def fake_post(url, body, headers, timeout=10.0):
            self.posts.append((url, copy.deepcopy(body), dict(headers)))
            return self.statuses.pop(0) if self.statuses else 204

        def submit(fn, *args):
            if self.defer:
                self.deferred.append((fn, args))
            else:
                fn(*args)

        self.patches = [patch.object(proposals, 'configured_gateway', lambda: self.gateway),
                        patch.object(proposals, 'configured_embedding_provider', P.FakeProvider),
                        patch.object(proposals, '_start_analysis', proposals.run_analysis),
                        patch.object(be_jobs, 'http_post', fake_post), patch.object(be_jobs, '_submit', submit),
                        patch.object(be_jobs, '_sleep', lambda s: None)]
        for item in self.patches:
            item.start()
        proposals._recovered = True
        lab_app = FastAPI()
        lab_app.middleware('http')(lab_auth.auth_middleware)
        lab_app.include_router(lab_auth.router)
        lab_app.include_router(proposals.router)
        self.lab = TestClient(lab_app)
        self.lab.post('/api/auth/register', json={'email': 'alice@example.com', 'password': P.PASSWORD})
        app = FastAPI()
        app.include_router(be_jobs.router)
        self.client = TestClient(app)

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.lab.close()
        self.client.close()
        self.env.stop()
        self.tmp.cleanup()

    def analyzed_project(self, link=True) -> str:
        files = {'rfp': ('rfp.md', P.RFP.encode()), 'proposal': ('제안서.md', P.PROPOSAL.encode()),
                 'expected_qa': ('qa.md', P.QA.encode())}
        response = self.lab.post('/api/proposals', data={'title': 'BE 연동'}, files=files)
        self.assertEqual(response.status_code, 202, response.text)
        pid = response.json()['proposal']['id']
        self.assertEqual(lab_store.get_proposal(pid, None)['status'], 'READY')
        if link:
            poc_files = lab_store.list_project_files(pid)
            be_registry.link_project('42', pid, be_jobs.build_file_map(document_request()['files'], poc_files))
        return pid

    def callbacks(self, suffix):
        return [(url, body, headers) for url, body, headers in self.posts if url.endswith(suffix)]


class BeJobsTest(BeJobsBase):
    # ---------------------------------------------------------------- persona-generation-jobs

    def test_persona_job_success_callback_matches_contract(self):
        pid = self.analyzed_project()
        request = persona_request()
        response = self.client.post('/internal/persona-generation-jobs', json=request)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), {'jobId': request['jobId'], 'attemptNo': 1, 'status': 'QUEUED'})
        [(url, body, headers)] = self.callbacks('/result')
        self.assertEqual(url, f"http://be.test/api/internal/persona-generation-jobs/{request['jobId']}/result")
        self.assertEqual(headers, {'Authorization': 'Bearer cb-token'})
        self.assertEqual(body['status'], 'SUCCEEDED', body)
        self.assertEqual(be_contract.validate('personaGenerationJobResult', body), [])
        self.assertEqual(CHECKS.check_persona_pair(request, body), [])
        self.assertEqual([m['personaId'] for m in body['personas']], [311, 312, 313, 314, 315])
        tec = body['personas'][1]
        self.assertEqual((tec['attributes']['judgeKey'], tec['attributes']['legacyRole']), ('J2', 'TEC'))
        self.assertEqual(tec['attributes']['voice'], 'coral')            # FEMALE, index 1 → marin·coral·sage[1]
        self.assertGreaterEqual(len(tec['prompt']), 20)
        question = tec['questions'][0]
        self.assertTrue(question['questionText'] if 'questionText' in question else question['text'])
        self.assertIn(question['meta']['evidenceRefs'][0]['fileId'], {'101', '103', '104'})   # PoC ids → BE ids
        self.assertEqual(question['meta']['judgeKey'], 'J2')
        refs = [q['questionRef'] for m in body['personas'] for q in m['questions']]
        self.assertEqual(len(refs), len(set(refs)))
        # registry links for P-06/P-07
        self.assertEqual(be_registry.personas_for(pid)['312']['judge_key'], 'J2')
        self.assertEqual(be_registry.question_for(question['questionRef'])['be_persona_id'], '312')
        # GET recovery returns the same body + jobId
        got = self.client.get(f"/internal/persona-generation-jobs/{request['jobId']}", params={'attemptNo': 1})
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.json(), {**body, 'jobId': request['jobId']})
        self.assertEqual(be_contract.validate('personaGenerationJobStatus', got.json()), [])

    def test_persona_result_attaches_verified_evidence_from_two_original_rfps(self):
        """실제 작업 경로가 BE를 호출하고 분리된 RFP 파일의 원문·좌표를 콜백과 GET에 보존한다."""
        request = persona_request(attempt=2)
        request['personas'] = request['personas'][:1]
        request['files'].append({**request['files'][0], 'fileId': '102',
                                 'storageKey': 'projects/42/files/102/source.pdf'})
        be_registry.link_project('42', 'poc', {'101': 'combined-rfp'})
        elements = [
            {'id': 'e00001', 'type': 'heading', 'text': '요구사항', 'level': 2, 'loc': {'page': 12}},
            {'id': 'e00002', 'type': 'list_item', 'text': '최소 37석 확보', 'loc': {'page': 12}},
            {'id': 'e00003', 'type': 'paragraph', 'text': '예비 장비 준비', 'loc': {'page': 13}},
        ]
        rendered = be_initial_drafts.doc_to_markdown({'elements': elements}).strip()
        refs = [{'file_id': 'combined-rfp', 'source_type': 'RFP', 'locator': 'paragraph:1', 'quote': quote}
                for quote in (rendered, '복구 목표 30분')]
        questions = [
            {'id': 'q-grounded', 'asker': 'J1', 'question_text': '좌석과 복구 목표는?', 'priority': 1, 'evidence_refs': refs},
            {'id': 'q-cached', 'asker': 'J1', 'question_text': '복구 목표를 설명해 주세요', 'priority': 5,
             'evidence_refs': refs[1:]},
            {'id': 'q-irrelevant', 'asker': 'J1', 'question_text': '관계없는 질문', 'priority': 2,
             'evidence_refs': [{**refs[0], 'quote': '최소 999석 확보'}]},
            {'id': 'q-duplicate', 'asker': 'J1', 'question_text': '출처를 특정할 수 없는 질문', 'priority': 2,
             'evidence_refs': [{**refs[0], 'quote': '공통 문구'}]},
            {'id': 'q-number', 'asker': 'J1', 'question_text': '숫자 표현이 다른 질문', 'priority': 2,
             'evidence_refs': [{**refs[0], 'quote': '달성률 37'}]},
        ]
        analysis = {'judges': [{'key': 'J1', 'name': '위원', 'base_role': 'BIZ'}], 'questions': questions}

        def chunk(file_id, order, element_id, page, quote):
            prefix = "🛠 검색 문맥\n"
            text = prefix + quote
            return {'fileId': file_id, 'fileType': 'RFP', 'text': text, 'sectionPath': ['요구사항'], 'chunkOrder': order,
                    'sourceRefs': [{'elementId': element_id, 'loc': {'page': page, 'bbox': [1, 2, 3, 4]},
                                    'textRange': {'start': len(prefix), 'end': len(text)}}]}

        first_page = [chunk('101', 0, 'e00002', 12, '최소  37석 확보')]
        first_page += [chunk('102', 0, 'e00001', 7, '복구 목표 30분')]
        first_page += [chunk('101', 1, 'e00003', 13, '예비 장비 준비'),
                       chunk('101', 2, 'e00004', 13, '공통 문구'),
                       chunk('101', 3, 'e00005', 13, '달성률 37%')]
        first_page += [chunk('101', order, f'e{order + 2:05d}', 13, f'보조 문구 {order}')
                       for order in range(4, 29)]
        second_page = [chunk('102', 1, 'e00002', 7, '공통 문구'),
                       chunk('102', 2, 'e00003', 7, '달성률 37/100')]
        cursors = []

        def respond(search_request):
            self.assertEqual(str(search_request.url), 'http://be.test/api/internal/project/42/chunks/search')
            self.assertEqual(search_request.headers['authorization'], 'Bearer cb-token')
            body = json.loads(search_request.content)
            self.assertEqual((body['jobId'], body['attemptNo'], body['fileIds']), (request['jobId'], 2, ['101', '102']))
            self.assertNotIn('queryEmbedding', body)
            cursors.append(body['afterChunkId'])
            if body['afterChunkId'] == '0':
                return httpx.Response(200, json={'data': {'indexStatus': 'READY', 'chunks': first_page,
                                                          'nextChunkId': '30'}})
            self.assertEqual(body['afterChunkId'], '30')
            return httpx.Response(200, json={'data': {'indexStatus': 'READY', 'chunks': second_page}})

        search_client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': 'true'}), \
                patch.object(be_jobs, '_ready_analysis', return_value=analysis), \
                patch.object(be_jobs.httpx, 'Client', return_value=search_client), \
                patch.object(be_chunk_search, 'query_embedding_provider') as provider:
            self.assertEqual(self.client.post('/internal/persona-generation-jobs', json=request).status_code, 202)
            provider.assert_not_called()

        [(_, result, _)] = self.callbacks('/result')
        self.assertEqual(result['status'], 'SUCCEEDED', result)
        self.assertEqual(be_contract.validate('personaGenerationJobResult', result), [])
        self.assertEqual(CHECKS.check_persona_pair(request, result), [])
        first, second = result['personas'][0]['questions']
        self.assertEqual([first['priority'], second['priority']], [1, 5])
        self.assertNotIn('evidence', first)
        self.assertEqual(
            [(r['fileId'], r['elementId'], r['page'], r['bbox'], r['quote']) for r in first['meta']['evidenceRefs']],
            [('101', 'e00002', 12, [1, 2, 3, 4], '최소  37석 확보'),
             ('101', 'e00003', 13, [1, 2, 3, 4], '예비 장비 준비'),
             ('102', 'e00001', 7, [1, 2, 3, 4], '복구 목표 30분')])
        self.assertEqual(second['meta']['evidenceRefs'], first['meta']['evidenceRefs'][2:])
        self.assertEqual(cursors, ['0', '30'])
        got = self.client.get(f"/internal/persona-generation-jobs/{request['jobId']}", params={'attemptNo': 2})
        self.assertEqual(got.json(), {**result, 'jobId': request['jobId']})

    def test_persona_job_fails_with_contract_code_when_be_evidence_is_unavailable(self):
        """BE 적재가 대기 중이면 검증되지 않은 근거를 성공 콜백에 보내지 않는다."""
        request = persona_request()
        request['personas'] = request['personas'][:1]
        be_registry.link_project('42', 'poc')
        analysis = {'judges': [{'key': 'J1', 'name': '위원', 'base_role': 'BIZ'}],
                    'questions': [{'id': 'q-wait', 'asker': 'J1', 'question_text': '요구사항은?',
                                   'evidence_refs': [{'source_type': 'RFP', 'quote': '원문'}]}]}
        with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': 'true'}), \
                patch.object(be_jobs, '_ready_analysis', return_value=analysis), \
                patch.object(be_chunk_search, 'citation_chunks', side_effect=ValueError('BE evidence index: PENDING')):
            self.assertEqual(self.client.post('/internal/persona-generation-jobs', json=request).status_code, 202)

        [(_, result, _)] = self.callbacks('/result')
        self.assertEqual(result, {'attemptNo': 1, 'status': 'FAILED', 'basePromptVersion': None,
                                  'errorCode': 'QUESTION_GENERATION_FAILED', 'personas': None})
        self.assertEqual(be_contract.validate('personaGenerationJobResult', result), [])

    def test_idempotency_rules(self):
        self.analyzed_project()
        self.defer = True
        request = persona_request()
        first = self.client.post('/internal/persona-generation-jobs', json=request)
        self.assertEqual(first.status_code, 202)
        # GET while queued: result fields null
        running = self.client.get(f"/internal/persona-generation-jobs/{request['jobId']}").json()
        self.assertEqual(running, {'jobId': request['jobId'], 'attemptNo': 1, 'status': 'QUEUED',
                                   'basePromptVersion': None, 'personas': None, 'errorCode': None})
        self.assertEqual(be_contract.validate('personaGenerationJobStatus', running), [])
        same = self.client.post('/internal/persona-generation-jobs', json=request)
        self.assertEqual((same.status_code, same.json()['status']), (202, 'QUEUED'))
        self.assertEqual(len(self.deferred), 1)                        # not re-run
        changed = copy.deepcopy(request)
        changed['personaSetId'] = '8'
        conflict = self.client.post('/internal/persona-generation-jobs', json=changed)
        self.assertEqual((conflict.status_code, conflict.json()), (409, {'error': {'code': 'JOB_ID_CONFLICT'}}))
        newer = self.client.post('/internal/persona-generation-jobs', json=persona_request(attempt=2))
        self.assertEqual((newer.status_code, newer.json()['attemptNo']), (202, 2))
        self.assertEqual(len(self.deferred), 2)
        late = self.client.post('/internal/persona-generation-jobs', json=persona_request(attempt=1, job='other'))
        self.assertEqual(late.status_code, 202)
        # attempt 1 finishes after attempt 2 exists → superseded, no callback
        fn, args = self.deferred[0]
        fn(*args)
        self.assertEqual(self.callbacks('/result'), [])
        fn, args = self.deferred[1]
        fn(*args)
        [(_, body, _)] = self.callbacks('/result')
        self.assertEqual((body['attemptNo'], body['status']), (2, 'SUCCEEDED'))
        # an older attempt arriving after a newer one is never re-run
        stale = copy.deepcopy(request)
        stale['personaSetId'] = '9'
        self.assertEqual(self.client.post('/internal/persona-generation-jobs', json=stale).status_code, 409)

    def test_invalid_request_and_unknown_job(self):
        bad = persona_request()
        bad['personas'][0]['field'] = 'MARKETING'
        response = self.client.post('/internal/persona-generation-jobs', json=bad)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['error']['code'], 'INVALID_REQUEST')
        self.assertTrue(response.json()['error']['details'])
        self.assertEqual(self.client.post('/internal/persona-generation-jobs', content=b'not json').status_code, 422)
        missing = self.client.get('/internal/persona-generation-jobs/nope')
        self.assertEqual((missing.status_code, missing.json()['error']['code']), (404, 'JOB_NOT_FOUND'))

    def test_analysis_not_ready(self):
        request = persona_request(project='99')                       # never linked
        self.assertEqual(self.client.post('/internal/persona-generation-jobs', json=request).status_code, 202)
        [(_, body, _)] = self.callbacks('/result')
        self.assertEqual(body, {'attemptNo': 1, 'status': 'FAILED', 'basePromptVersion': None,
                                'errorCode': 'ANALYSIS_NOT_READY', 'personas': None})
        self.assertEqual(be_contract.validate('personaGenerationJobResult', body), [])

    def test_default_objects_match_org_be_generated_question(self):
        """BE PR #42 GeneratedQuestion: text(str) + priority(int) 필수, 나머지는 questions.metadata(JSONB)."""
        self.analyzed_project()
        self.client.post('/internal/persona-generation-jobs', json=persona_request())
        [(_, body, _)] = self.callbacks('/result')
        for member in body['personas']:
            self.assertIsInstance(member['personaId'], int)
            for q in member['questions']:
                self.assertIsInstance(q['text'], str)
                self.assertTrue(q['text'].strip())
                self.assertIsInstance(q['priority'], int)
                self.assertNotEqual(q['priority'], 0)                        # BE: priority 0 = 출제 제외
                metadata = {k: v for k, v in q.items() if k not in ('text', 'priority')}
                self.assertIn('questionRef', metadata)                        # 세션 시작 때 AI가 되찾는 키
                self.assertLess(len(json.dumps(metadata, ensure_ascii=False).encode()), 20_000)
                self.assertNotIn('evidence', q)                                # 중복 제거(meta.evidenceRefs에 있음)
                self.assertTrue(q['meta']['evidenceRefs'])
        self.assertLess(len(json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode()), 250_000)

    def test_slim_trims_low_priority_to_fit_limit(self):
        result = {'personas': [{'personaId': 1, 'prompt': 'p' * 30, 'questions': [
            {'text': f'질문{i}', 'priority': 1 + i % 5, 'questionRef': str(i), 'meta': {'evidenceRefs': [], 'pad': 'x' * 900},
             'evidence': [{'quote': 'y' * 300}]} for i in range(12)]}]}
        with patch.dict(os.environ, {'PTSSAM_BE_MAX_CALLBACK_BYTES': '6000'}):
            slim = be_jobs.slim_for_be(result)
        kept = slim['personas'][0]['questions']
        self.assertGreaterEqual(len(kept), 5)
        self.assertLess(len(kept), 12)
        self.assertTrue(all('evidence' not in q for q in kept))
        self.assertLessEqual(max(q['priority'] for q in kept), 5)
        self.assertIn(1, [q['priority'] for q in kept])                       # 우선순위 높은 질문은 남김

    def test_strings_when_objects_off(self):
        """새 콜백 형식이 배포되지 않은 BE: PTSSAM_BE_QUESTIONS_AS_OBJECTS=off → 문자열 + 로컬 보관."""
        self.analyzed_project()
        with patch.dict(os.environ, {'PTSSAM_BE_QUESTIONS_AS_OBJECTS': 'off'}):
            self.client.post('/internal/persona-generation-jobs', json=persona_request())
        [(_, body, _)] = self.callbacks('/result')
        self.assertEqual(body['status'], 'SUCCEEDED')
        for member in body['personas']:
            self.assertIsInstance(member['personaId'], int)
            self.assertTrue(member['prompt'].strip())
            self.assertTrue(member['questions'] and all(isinstance(q, str) and q.strip() for q in member['questions']))
        self.assertLessEqual(len(body['basePromptVersion']), 128)
        self.assertEqual(be_contract.validate('personaGenerationJobResult', body), [])
        text = body['personas'][0]['questions'][0]
        stored = be_jobs.question_meta_fallback(311, text)
        self.assertEqual(stored['text'], text)
        self.assertIn('meta', stored)

    def test_duplicate_field_personas_get_unique_refs(self):
        self.analyzed_project()
        request = persona_request()
        request['personas'].append({'personaId': '316', 'name': '위원6', 'position': 'RESEARCHER',
                                    'field': 'TECHNOLOGY', 'specialty': '통신', 'gender': 'MALE', 'affinity': None})
        self.client.post('/internal/persona-generation-jobs', json=request)
        [(_, body, _)] = self.callbacks('/result')
        self.assertEqual(body['status'], 'SUCCEEDED', body)
        self.assertEqual(CHECKS.check_persona_pair(request, body), [])
        refs = [q['questionRef'] for m in body['personas'] for q in m['questions']]
        self.assertEqual(len(refs), len(set(refs)))
        self.assertEqual(body['personas'][5]['attributes']['questionAttitude'], 'NEUTRAL')

    def test_bearer_auth(self):
        with patch.dict(os.environ, {'DOCUMENT_JOB_DISPATCH_TOKEN': 'secret-in'}):
            self.assertEqual(self.client.post('/internal/persona-generation-jobs', json=persona_request()).status_code, 401)
            self.assertEqual(self.client.get('/internal/document-jobs/x',
                                             headers={'Authorization': 'Bearer wrong'}).status_code, 401)
            ok = self.client.post('/internal/persona-generation-jobs', json=persona_request(),
                                  headers={'Authorization': 'Bearer secret-in'})
            self.assertEqual(ok.status_code, 202)
        with patch.dict(os.environ, {'PTSSAM_INTERNAL_TOKEN': 'legacy'}):
            self.assertEqual(self.client.get('/internal/persona-generation-jobs/x').status_code, 401)

    def test_callback_retry_policy(self):
        self.statuses = [503, 503, 204]
        self.assertEqual(be_jobs.post_to_be('/internal/x', {}), 204)
        self.assertEqual(len(self.posts), 3)
        self.posts.clear()
        self.statuses = [409]
        self.assertEqual(be_jobs.post_to_be('/internal/x', {}), 409)
        self.assertEqual(len(self.posts), 1)
        with patch.dict(os.environ, {'PTSSAM_BE_BASE_URL': ''}):
            self.assertIsNone(be_jobs.post_to_be('/internal/x', {}))

    # ---------------------------------------------------------------- document-jobs

    def test_document_job_success_without_drafts(self):
        """옛 흐름: 분석 완료 콜백만. 조직 BE의 personas/initial은 id(PersonaDraft)를 받으므로 여기서는 보내지 않는다."""
        pid = self.analyzed_project(link=False)
        request = document_request(poc=pid)
        response = self.client.post('/internal/document-jobs', json=request)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), {'jobId': request['jobId'], 'projectId': '42', 'status': 'QUEUED'})
        self.assertEqual([url for url, _, _ in self.posts],
                         [f"http://be.test/api/internal/document-jobs/{request['jobId']}/result"])
        self.assertEqual(self.posts[0][1], {'status': 'SUCCEEDED', 'errorCode': None})
        self.assertEqual(be_contract.validate('documentJobResult', self.posts[0][1]), [])
        linked, file_map = be_registry.project_for('42')
        self.assertEqual(linked, pid)
        self.assertEqual(set(file_map), {'101', '103', '104'})
        status = self.client.get(f"/internal/document-jobs/{request['jobId']}").json()
        self.assertEqual(status, {'jobId': request['jobId'], 'status': 'SUCCEEDED', 'errorCode': None})
        self.client.post('/internal/persona-generation-jobs', json=persona_request())
        self.assertEqual(self.callbacks('persona-generation-jobs/0b6c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10/result')[0][1]['status'],
                         'SUCCEEDED')

    def test_document_job_rules(self):
        pid = self.analyzed_project(link=False)
        self.client.post('/internal/document-jobs', json=document_request(poc=pid))
        same = self.client.post('/internal/document-jobs', json=document_request(poc=pid))
        self.assertEqual((same.status_code, same.json()['status']), (202, 'SUCCEEDED'))
        self.assertEqual(self.client.post('/internal/document-jobs',
                                          json=document_request(poc='other')).status_code, 409)
        two_proposals = document_request(job='j2')
        two_proposals['files'].append({'fileId': '105', 'fileType': 'PROPOSAL', 'storageKey': 'projects/42/files/105/source.md'})
        response = self.client.post('/internal/document-jobs', json=two_proposals)
        self.assertEqual((response.status_code, response.json()['error']['code']), (422, 'INVALID_FILE_SET'))
        self.posts.clear()
        self.client.post('/internal/document-jobs', json=document_request(job='j3', project='77'))
        self.assertEqual(self.posts[-1][1], {'status': 'FAILED', 'errorCode': 'PARSED_DOCUMENT_NOT_FOUND'})
        self.assertEqual(len(self.posts), 1)


if __name__ == '__main__':
    unittest.main()
