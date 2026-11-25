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

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import be_contract, be_jobs, be_registry, lab_auth, lab_store, proposals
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


class PersonaAwareGateway(AgentFakeGateway):
    """위원 설정(세부 분야)이 바뀐 위원 에이전트 호출이면 그 세부 분야로 질문을 만든다(기본 위원은 기존 문구 그대로)."""

    def _judge_question_set(self, payload):
        data = super()._judge_question_set(payload)
        judge = payload['judge']
        if '관점에서만 묻는다' in str(judge.get('persona_prompt') or ''):
            for n, q in enumerate(data['questions'], 1):
                q['question_text'] = f"{judge['key']} {judge.get('specialty')} 질문 {n}: 이 세부 분야의 검증 계획은 무엇입니까?"
        return data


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
            'DOCUMENT_JOB_DISPATCH_TOKEN': '', 'PTSSAM_INTERNAL_TOKEN': '', 'DOCUMENT_JOB_CALLBACK_TOKEN': '',
            'PTSSAM_BE_CALLBACK_TOKEN': 'cb-token', 'PTSSAM_BE_QUESTIONS_AS_OBJECTS': ''})
        self.env.start()
        self.gateway = PersonaAwareGateway()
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

    def test_persona_job_accepts_ten_targets_and_rejects_eleven(self):
        """위원 10명의 요청은 완료하고 11명 요청은 접수 단계에서 거절한다."""
        self.analyzed_project()
        path = '/internal/persona-generation-jobs'
        request = persona_request()
        request['personas'] += [
            {**persona, 'personaId': str(316 + index), 'name': f'추가 위원 {index}'}
            for index, persona in enumerate(request['personas'])
        ]

        accepted = self.client.post(path, json=request)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        [(_, result, _)] = self.callbacks('/result')
        self.assertEqual(result['status'], 'SUCCEEDED', result)
        self.assertEqual([member['personaId'] for member in result['personas']], list(range(311, 321)))

        oversized = persona_request(job='817ea85a-e80d-4503-936e-fddd9bf6bfc2')
        oversized['personas'] = [*request['personas'], {**request['personas'][0], 'personaId': '321'}]
        rejected = self.client.post(path, json=oversized)
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(rejected.json()['error']['code'], 'INVALID_REQUEST')
        self.assertEqual(self.client.get(f"{path}/{oversized['jobId']}").status_code, 404)
        self.assertEqual(len(self.callbacks('/result')), 1)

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

    def test_custom_persona_gets_own_questions_and_refs_keep_original_owner(self):
        """PR #66 재현(원종현 11/25): 최초 구성 → 새 jobId·personaSetId 로 같은 분야 커스텀 위원 999."""
        self.analyzed_project()
        first = persona_request()
        self.client.post('/internal/persona-generation-jobs', json=first)
        [(_, body1, _)] = self.callbacks('/result')
        tech1 = next(m for m in body1['personas'] if m['attributes']['fieldCode'] == 'TECHNOLOGY')
        tech_pid = str(tech1['personaId'])
        refs1 = {q['questionRef'] for m in body1['personas'] for q in m['questions']}
        first_ref = tech1['questions'][0]['questionRef']
        self.assertEqual(be_registry.question_for(first_ref)['be_persona_id'], tech_pid)

        custom = {'jobId': '9a1b2c3d-0000-4000-8000-000000000999', 'attemptNo': 1, 'projectId': '42',
                  'personaSetId': '8', 'files': first['files'],
                  'personas': [{'personaId': '999', 'name': '클라우드 위원', 'position': 'INDUSTRY_EXPERT',
                                'field': 'TECHNOLOGY', 'specialty': '클라우드', 'gender': 'MALE',
                                'affinity': 'NEUTRAL'}]}
        response = self.client.post('/internal/persona-generation-jobs', json=custom)
        self.assertEqual(response.status_code, 202, response.text)
        body2 = self.callbacks('/result')[-1][1]
        self.assertEqual(body2['status'], 'SUCCEEDED', body2)
        self.assertEqual([str(m['personaId']) for m in body2['personas']], ['999'])          # 새 위원 결과만
        member = body2['personas'][0]
        texts1 = {q['text'] for q in tech1['questions']}
        texts2 = [q['text'] for q in member['questions']]
        self.assertTrue(texts2 and not set(texts2) & texts1)                                  # 위원 설정 반영
        self.assertTrue(all('클라우드' in t for t in texts2))
        refs2 = {q['questionRef'] for q in member['questions']}
        self.assertFalse(refs2 & refs1)                                                       # 새 참조
        self.assertEqual(be_registry.question_for(first_ref)['be_persona_id'], tech_pid)     # 기존 참조 유지
        self.assertTrue(all(be_registry.question_for(r)['be_persona_id'] == '999' for r in refs2))
        for ref in refs2:
            qid = be_registry.question_for(ref)['question_id']
            self.assertEqual(be_registry.persona_question(qid)['be_persona_id'], '999')

        # 같은 작업·시도 재전송: 기존 결과, 콜백·질문 중복 없음
        calls, saved = len(self.callbacks('/result')), be_registry.persona_questions(custom['jobId'], '999')
        again = self.client.post('/internal/persona-generation-jobs', json=custom)
        self.assertEqual((again.status_code, again.json()['status']), (202, 'SUCCEEDED'))
        self.assertEqual(len(self.callbacks('/result')), calls)
        self.assertEqual(be_registry.persona_questions(custom['jobId'], '999'), saved)
        rerun = be_jobs.run_persona_job(custom['jobId'], 1)
        self.assertEqual({q['questionRef'] for q in rerun['personas'][0]['questions']}, refs2)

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
