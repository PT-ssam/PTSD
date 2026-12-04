"""조직 BE(develop) 최초 위원 초안 작업: /internal/initial-persona-draft-jobs (fakes only, no network)."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import be_contract, be_initial_drafts as D, be_jobs, be_registry, lab_store
from tests import test_proposals as P
from tests.test_be_jobs import BeJobsBase, persona_request

FIELD_IDS = {'재무': '1', '기술': '2', '보안': '3', '도메인': '4', '운영': '5'}


def options():
    """BE findDraftOptions 형태: id·name(+fieldId)만, code 없음."""
    return {'requiredFields': [{'id': i, 'name': n} for n, i in FIELD_IDS.items()],
            'positions': [{'id': '11', 'name': '교수'}, {'id': '12', 'name': '발주기관 담당자'},
                          {'id': '13', 'name': '산업계 전문가'}, {'id': '14', 'name': '컨설턴트'}, {'id': '15', 'name': '연구원'}],
            'genders': [{'id': '21', 'name': '남성'}, {'id': '22', 'name': '여성'}],
            'affinities': [{'id': '31', 'name': '우호'}, {'id': '32', 'name': '중립'}, {'id': '33', 'name': '공격적'}],
            'specialties': [{'id': '41', 'name': '철도 신호', 'fieldId': '2'}]}


def draft_request(job='9a0c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10', project='42', poc=None):
    body = {'jobId': job, 'projectId': project,
            'files': [{'fileId': '101', 'fileType': 'RFP', 'embeddingJobId': 'e1'},
                      {'fileId': '103', 'fileType': 'PROPOSAL', 'embeddingJobId': 'e3'},
                      {'fileId': '104', 'fileType': 'EXPECTED_QA', 'embeddingJobId': 'e4'}],
            'options': options()}
    if poc:
        body['pocProjectId'] = poc
    return body


def doc_json(text: str) -> dict:
    elements = []
    for n, para in enumerate([p for p in text.split('\n') if p.strip()], 1):
        kind = 'heading' if para.startswith('#') else 'paragraph'
        elements.append({'id': f'e{n:05d}', 'type': kind, 'level': 1, 'text': para.lstrip('# ').strip(),
                         'loc': {'page': 1 + n // 20}})
    return {'schema': 'ptssam.parse/v1', 'elements': elements}


class InitialDraftTest(BeJobsBase):
    def setUp(self):
        super().setUp()
        for item in (patch.object(D, '_submit', lambda fn, *a: fn(*a)),):
            item.start()
            self.patches.append(item)
        app = FastAPI()
        app.include_router(D.router)
        self.drafts = TestClient(app)

    def tearDown(self):
        self.drafts.close()
        super().tearDown()

    def assert_valid_result(self, body):
        self.assertEqual(be_contract.validate('initialDraftJobResult', body), [], body)

    def test_ai_startup_recovers_draft_and_persona_jobs(self):
        """기동 시 대기 작업은 다시 실행하고, 끊긴 작업은 같은 ID·시도로 실패 상태를 조회한다."""
        from src import service_app

        draft_path = '/internal/initial-persona-draft-jobs'
        persona_path = '/internal/persona-generation-jobs'
        completed_draft = draft_request(job='completed-draft')
        completed_persona = persona_request(job='completed-persona')
        self.analyzed_project()
        self.assertEqual(self.drafts.post(draft_path, json=completed_draft).status_code, 202)
        self.assertEqual(self.client.post(persona_path, json=completed_persona).status_code, 202)
        self.posts.clear()

        # 이전 프로세스가 접수 후 큐를 비우지 못한 상태를 SQLite에만 남긴다.
        with patch.object(D, '_submit', lambda *_args: None):
            self.assertEqual(self.drafts.post(draft_path, json=draft_request(job='queued-draft')).status_code, 202)
            self.assertEqual(self.drafts.post(draft_path, json=draft_request(
                job='running-draft', project='43')).status_code, 202)
        self.defer = True
        for job in ('queued-persona', 'running-persona'):
            self.assertEqual(self.client.post(persona_path, json=persona_request(job=job, attempt=2)).status_code, 202)
        D._set('running-draft', status='RUNNING')
        be_jobs._set_persona('running-persona', 2, status='RUNNING')
        self.deferred.clear()
        self.defer = False

        with (patch.object(service_app, 'legacy', False), patch.object(service_app, 'validate_file_config'),
              TestClient(service_app.app) as client):
            queued_draft = client.get(f'{draft_path}/queued-draft').json()
            self.assert_valid_result(queued_draft)
            self.assertEqual(queued_draft['status'], 'SUCCEEDED')
            running_draft = client.get(f'{draft_path}/running-draft').json()
            self.assert_valid_result(running_draft)
            self.assertEqual(running_draft, {'jobId': 'running-draft', 'projectId': '43',
                                           'status': 'FAILED', 'errorCode': 'AI_JOB_INTERRUPTED', 'personas': None})
            queued_persona = client.get(f'{persona_path}/queued-persona?attemptNo=2').json()
            self.assertEqual((queued_persona['status'], queued_persona['attemptNo']), ('SUCCEEDED', 2))
            running_persona = client.get(f'{persona_path}/running-persona?attemptNo=2').json()
            self.assertEqual(be_contract.validate('personaGenerationJobStatus', running_persona), [])
            self.assertEqual(running_persona, {'jobId': 'running-persona', 'attemptNo': 2, 'status': 'FAILED',
                                              'errorCode': 'AI_JOB_INTERRUPTED', 'personas': None,
                                              'basePromptVersion': None})
            self.assertEqual(client.get(f'{draft_path}/completed-draft').json()['status'], 'SUCCEEDED')
            self.assertEqual(client.get(f'{persona_path}/completed-persona').json()['status'], 'SUCCEEDED')
        [(draft_url, draft_result, _)] = self.callbacks('/personas/initial')
        self.assertTrue(draft_url.endswith('/project/42/personas/initial'))
        self.assertEqual(draft_result['jobId'], 'queued-draft')
        [(persona_url, persona_result, _)] = self.callbacks('/result')
        self.assertTrue(persona_url.endswith('/queued-persona/result'))
        self.assertEqual(persona_result['attemptNo'], 2)

    def test_linked_project_drafts_with_option_ids(self):
        pid = self.analyzed_project()
        request = draft_request()
        response = self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        self.assertEqual(response.status_code, 202, response.text)
        got = self.drafts.get(f"/internal/initial-persona-draft-jobs/{request['jobId']}").json()
        self.assert_valid_result(got)
        self.assertEqual((got['status'], got['errorCode'], got['projectId']), ('SUCCEEDED', None, '42'))
        drafts = got['personas']
        self.assertEqual(sorted(d['fieldId'] for d in drafts), sorted(FIELD_IDS.values()))
        valid = {g: {o['id'] for o in request['options'][g]} for g in ('positions', 'genders', 'affinities')}
        for d in drafts:
            self.assertEqual(set(d), {'name', 'positionId', 'fieldId', 'specialtyId',
                                      'specialtyIds', 'technologySpecialtyRefs', 'genderId', 'affinityId'})
            self.assertIn(d['positionId'], valid['positions'])
            self.assertIn(d['genderId'], valid['genders'])
            self.assertIn(d['affinityId'], valid['affinities'])
        tec = next(d for d in drafts if d['fieldId'] == '2')
        self.assertEqual((tec['positionId'], tec['genderId'], tec['affinityId']), ('13', '21', '33'))  # 산업계·남·공격
        callback = {'jobId': request['jobId'], 'technologySpecialties': got['technologySpecialties'], 'personas': drafts}
        self.assertEqual(be_contract.validate('registerInitialPersonaSetRequest', callback), [])
        # callback to BE personas/initial with the same body
        [(url, body, headers)] = self.callbacks('/personas/initial')
        self.assertEqual(url, 'http://be.test/api/internal/project/42/personas/initial')
        self.assertEqual(body, callback)
        self.assertEqual(headers, {'Authorization': 'Bearer cb-token'})
        self.assertEqual(be_registry.project_for('42')[0], pid)

    def test_seed_032_positions_and_project_specialties(self):
        """develop fa79278: 직책 시드 실무진/팀장/임원/대학교수, 성향 '공격', 프로젝트별 세부분야 프리셋."""
        self.analyzed_project()
        request = draft_request(job='seed032')
        opts = request['options']
        opts['positions'] = [{'id': '1', 'name': '실무진'}, {'id': '2', 'name': '팀장'},
                             {'id': '3', 'name': '임원'}, {'id': '4', 'name': '대학교수'}]
        opts['genders'] = [{'id': '1', 'name': '남성'}, {'id': '2', 'name': '여성'}]
        opts['affinities'] = [{'id': '1', 'name': '우호'}, {'id': '2', 'name': '중립'}, {'id': '3', 'name': '공격'}]
        presets = {'1': ['사업비 산정', '원가 · 예산'], '2': ['아키텍처', '데이터'], '3': ['정보보호 관리', '개인정보'],
                   '4': ['정책 · 제도', '업무 프로세스'], '5': ['유지보수', '장애 대응']}
        opts['specialties'] = [{'id': f'{f}{n}', 'name': name, 'fieldId': f}
                               for f, names in presets.items() for n, name in enumerate(names)]
        self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        got = self.drafts.get('/internal/initial-persona-draft-jobs/seed032').json()
        self.assertEqual(got['status'], 'SUCCEEDED', got)
        by_field = {d['fieldId']: d for d in got['personas']}
        self.assertEqual({f: d['positionId'] for f, d in by_field.items()},
                         {'1': '4', '2': '1', '3': '1', '4': '3', '5': '2'})   # 재무=교수, 기술·보안=실무진, 도메인=임원, 운영=팀장
        self.assertEqual(len({d['positionId'] for d in got['personas']}), 4)
        self.assertEqual(by_field['2']['affinityId'], '3')                       # 기술 = 공격
        for field, draft in by_field.items():
            self.assertTrue(draft['specialtyId'] and draft['specialtyId'].startswith(field), draft)

    def test_idempotency_and_validation(self):
        self.analyzed_project()
        request = draft_request()
        self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        again = self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        self.assertEqual((again.status_code, again.json()['status']), (202, 'SUCCEEDED'))
        self.assertEqual(len(self.callbacks('/personas/initial')), 1)            # not re-run
        changed = copy.deepcopy(request)
        changed['options']['genders'] = changed['options']['genders'][:1]
        self.assertEqual(self.drafts.post('/internal/initial-persona-draft-jobs', json=changed).status_code, 409)
        bad = draft_request(job='bad')
        del bad['options']
        response = self.drafts.post('/internal/initial-persona-draft-jobs', json=bad)
        self.assertEqual((response.status_code, response.json()['error']['code']), (422, 'INVALID_REQUEST'))
        missing = self.drafts.get('/internal/initial-persona-draft-jobs/nope')
        self.assertEqual((missing.status_code, missing.json()['error']['code']), (404, 'JOB_NOT_FOUND'))
        with patch.dict(os.environ, {'DOCUMENT_JOB_DISPATCH_TOKEN': 'in'}):
            self.assertEqual(self.drafts.get(f"/internal/initial-persona-draft-jobs/{request['jobId']}").status_code, 401)

    def test_queued_shape_while_running(self):
        row = {'job_id': 'j', 'project_id': '42', 'status': 'QUEUED', 'error_code': None, 'personas_json': None}
        body = D.status_body(row)
        self.assertEqual(body, {'jobId': 'j', 'projectId': '42', 'status': 'QUEUED', 'errorCode': None, 'personas': None})
        self.assert_valid_result(body)

    def test_legacy_poc_cannot_supply_unmatched_multipart_request(self):
        pid = self.analyzed_project(link=False)
        request = draft_request(poc=pid)
        request['files'].append({'fileId': '105', 'fileType': 'PROPOSAL', 'embeddingJobId': 'e5'})
        self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        result = self.drafts.get(f"/internal/initial-persona-draft-jobs/{request['jobId']}").json()
        self.assertEqual((result['status'], result['errorCode']), ('FAILED', 'PARSED_DOCUMENT_NOT_FOUND'))
        self.assertFalse(self.callbacks('/personas/initial'))
        self.assertIsNone(be_registry.project_for('42'))

        single = draft_request(job='single-proposal', poc=pid)
        self.drafts.post('/internal/initial-persona-draft-jobs', json=single)
        result = self.drafts.get('/internal/initial-persona-draft-jobs/single-proposal').json()
        self.assertEqual(result['status'], 'SUCCEEDED')
        from src.ai_eval.interfaces import open_doc_store
        summary = open_doc_store().get_summaries(pid)['PROPOSAL']
        self.assertEqual(summary['source_file_ids'], [be_registry.project_for('42')[1]['103']])
        self.assertEqual(summary['_meta']['file_id'], summary['source_file_ids'][0])

    def test_multipart_requires_identity_even_for_nonproposal_sources(self):
        files = [{'fileType': kind, 'fileId': fid}
                 for kind, fid in [('PROPOSAL', '1'), ('PROPOSAL', '2'), ('RFP', '3')]]
        rows = [{'id': 'local-' + f['fileId'], 'kind': f['fileType'], 'be_file_id': f['fileId']} for f in files]
        del rows[-1]['be_file_id']
        with self.assertRaises(be_jobs.JobFailed) as error:
            be_jobs.build_file_map(files, rows)
        self.assertEqual(error.exception.code, 'PARSED_DOCUMENT_NOT_FOUND')

    def test_doc_json_materializes_poc_project(self):
        root = Path(self.tmp.name) / 'docjson'
        request = draft_request()
        documents = {'101': P.RFP, '103': P.PROPOSAL, '104': P.QA}
        for kind, ids, content in [('PROPOSAL', range(105, 109), P.PROPOSAL),
                                   ('RFP', range(201, 206), P.RFP),
                                   ('ADDITIONAL', range(301, 307), '추가 자료')]:
            for number in ids:
                file_id = str(number)
                request['files'].append({'fileId': file_id, 'fileType': kind, 'embeddingJobId': 'e' + file_id})
                documents[file_id] = content + f'\n원본 고유 근거 {file_id}'
        request['pocProjectId'] = 'outdated-project'
        for item in request['files']:
            item['docJsonKey'] = D.doc_json_key('42', item['fileId'])
        for file_id, text in documents.items():
            path = root / D.doc_json_key('42', file_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc_json(text), ensure_ascii=False), encoding='utf-8')
        with patch.dict(os.environ, {'PTSSAM_DOCJSON_DIR': str(root)}):
            self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        got = self.drafts.get('/internal/initial-persona-draft-jobs/9a0c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10').json()
        self.assertEqual(got['status'], 'SUCCEEDED', got)
        pid, file_map = be_registry.project_for('42')
        self.assertEqual(lab_store.get_proposal(pid, None)['status'], 'READY')
        self.assertEqual(set(file_map), set(documents))
        rows = {row['be_file_id']: row for row in lab_store.list_project_files(pid)}
        from src.ai_eval.proposals import parse_file
        ingest = be_jobs._ready_analysis(pid)['ingest']
        self.assertEqual({row['file_id'] for row in ingest if row['evidence_count'] > 0}, set(file_map.values()))
        self.assertEqual(len(set(file_map.values())), len(documents))
        from src.ai_eval.interfaces import open_doc_store
        summary = open_doc_store().get_summaries(pid)['PROPOSAL']
        self.assertIsNone(summary['_meta']['file_id'])
        self.assertEqual(set(summary['source_file_ids']),
                         {file_map[f['fileId']] for f in request['files'] if f['fileType'] == 'PROPOSAL'})
        for number in range(105, 109):
            file_id = str(number)
            refs = parse_file(rows[file_id])[0].excerpts
            self.assertTrue(any(f'원본 고유 근거 {file_id}' in ref.quote and ref.file_id == file_map[file_id]
                                for ref in refs))
        replay = self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        self.assertEqual((replay.status_code, replay.json()['status']), (202, 'SUCCEEDED'))
        self.assertEqual(be_registry.project_for('42'), (pid, file_map))
        # the persona job now works off the materialised project
        self.client.post('/internal/persona-generation-jobs', json=persona_request())
        [(_, body, _)] = self.callbacks('persona-generation-jobs/0b6c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10/result')
        self.assertEqual(body['status'], 'SUCCEEDED', body)

    def test_invalid_expected_qa_reaches_draft_status_lookup(self):
        request = draft_request(job='bad-format')
        texts = {'101': P.RFP, '103': P.PROPOSAL, '104': 'PRIVATE_UNLABELED_CONTENT'}
        with patch.object(D, 'fetch_doc_json', side_effect=lambda _, fid, key: doc_json(texts[fid])), \
                self.assertLogs('ptssam', level='WARNING') as logs:
            response = self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        self.assertEqual(response.status_code, 202)
        result = self.drafts.get('/internal/initial-persona-draft-jobs/bad-format').json()
        self.assert_valid_result(result)
        self.assertEqual((result['status'], result['errorCode'], result['personas']),
                         ('FAILED', 'EXPECTED_QA_FORMAT_INVALID', None))
        self.assertNotIn(texts['104'], str(logs.output))
        self.assertFalse(self.callbacks('/personas/initial'))

    def test_versioned_artifacts_replace_the_mapping_for_a_reused_project_id(self):
        old_project = self.analyzed_project()
        request = draft_request()
        root = Path(self.tmp.name) / 'docjson'
        texts = {'101': P.RFP, '103': P.PROPOSAL, '104': P.QA}
        for item in request['files']:
            file_id = item['fileId']
            item['docJsonKey'] = (f'dev/2026.11.25/projects/42/files/{file_id}/'
                                  '9a0c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10/file-jobs/v1/parsed/doc.json')
            path = root / item['docJsonKey']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc_json(texts[file_id]), ensure_ascii=False), encoding='utf-8')
        with patch.dict(os.environ, {'PTSSAM_DOCJSON_DIR': str(root)}):
            response = self.drafts.post('/internal/initial-persona-draft-jobs', json=request)
        self.assertEqual(response.status_code, 202, response.text)
        got = self.drafts.get(f"/internal/initial-persona-draft-jobs/{request['jobId']}").json()
        self.assertEqual(got['status'], 'SUCCEEDED', got)
        self.assertNotEqual(be_registry.project_for('42')[0], old_project)

    def test_late_draft_cannot_replace_a_newer_project_mapping(self):
        old_project = self.analyzed_project()
        new_project = self.analyzed_project(link=False)
        old = draft_request()
        new = draft_request(job='9a0c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f20')
        legacy = draft_request(job='9a0c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f30')
        old['submittedAt'] = '2026-11-25T02:00:00.000001Z'
        new['submittedAt'] = '2026-11-25T02:00:00.000002Z'
        with patch.object(D, '_submit'):
            for request in (new, old, legacy):
                self.assertEqual(self.drafts.post('/internal/initial-persona-draft-jobs', json=request).status_code, 202)

        with patch.object(D, 'resolve_project', return_value=new_project):
            self.assertEqual(D.run_draft_job(new['jobId'])['status'], 'SUCCEEDED')
        with patch.object(D, 'resolve_project', return_value=old_project):
            for request in (old, legacy):
                stale = D.run_draft_job(request['jobId'])
                self.assertEqual((stale['status'], stale['errorCode']), ('FAILED', 'PERSONA_DRAFT_SUPERSEDED'))
        self.assertEqual(be_registry.project_for('42')[0], new_project)
        self.assertEqual([body['jobId'] for _, body, _ in self.callbacks('/personas/initial')], [new['jobId']])

    def test_failures(self):
        # nothing linked, no doc.json source → FAILED with a BE-valid error code, personas null
        self.drafts.post('/internal/initial-persona-draft-jobs', json=draft_request(project='77'))
        got = self.drafts.get('/internal/initial-persona-draft-jobs/9a0c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10').json()
        self.assertEqual((got['status'], got['errorCode'], got['personas']), ('FAILED', 'PARSED_DOCUMENT_NOT_FOUND', None))
        self.assert_valid_result(got)
        # BE rejects the drafts (4xx) → FAILED so the GET does not hand out the rejected list
        self.analyzed_project()
        self.statuses = [400]
        self.drafts.post('/internal/initial-persona-draft-jobs', json=draft_request(job='j2'))
        got = self.drafts.get('/internal/initial-persona-draft-jobs/j2').json()
        self.assertEqual((got['status'], got['errorCode']), ('FAILED', 'PERSONA_DRAFT_REJECTED'))
        # unknown required field name
        req = draft_request(job='j3')
        req['options']['requiredFields'].append({'id': '9', 'name': '마케팅'})
        self.drafts.post('/internal/initial-persona-draft-jobs', json=req)
        self.assertEqual(self.drafts.get('/internal/initial-persona-draft-jobs/j3').json()['errorCode'], 'PERSONA_DRAFT_INVALID')

    def test_callback_off_still_serves_get(self):
        self.analyzed_project()
        with patch.dict(os.environ, {'PTSSAM_BE_DRAFT_CALLBACK': 'off'}):
            self.drafts.post('/internal/initial-persona-draft-jobs', json=draft_request())
        self.assertEqual(self.callbacks('/personas/initial'), [])
        self.assertEqual(self.drafts.get('/internal/initial-persona-draft-jobs/9a0c2d0e-3e0a-4b7f-8f3e-6c1d2a9e4f10')
                         .json()['status'], 'SUCCEEDED')

    def test_doc_to_markdown(self):
        md = D.doc_to_markdown({'elements': [{'type': 'heading', 'level': 2, 'text': '사업 개요', 'loc': {'page': 3}},
                                             {'type': 'paragraph', 'text': '152량', 'loc': {'page': 3}},
                                             {'type': 'list_item', 'text': '옵션 58량', 'loc': {'logical_page': 4}},
                                             {'type': 'figure', 'caption': '차량 단면도'}]})
        self.assertEqual(md, '[p.3]\n\n## 사업 개요\n152량\n\n[p.4]\n- 옵션 58량\n[그림] 차량 단면도\n')



def test_report_paragraph_resolves_unique_quote_across_rfp_files():
    """합본 RFP의 원문 파일을 복원하고 두 파일에 겹치는 문구는 임의로 연결하지 않는다."""
    unique = {'elementId': 'paragraph:11', 'quote': '복구 시간은 4시간', 'fileId': '9', 'fileType': 'RFP'}
    repeated = {**unique, 'elementId': 'paragraph:1', 'quote': '공통 제목'}
    direct = {**unique, 'elementId': 'e00002'}
    report = {'questions': [{'evidence': [direct, repeated], 'claimChecks': [{'evidence': unique}]}]}
    files = [{'fileId': i, 'fileType': 'RFP', 'docJsonKey': f'retry/{i}'} for i in ('9', '10')]
    first = {'elements': [{'id': 'e00001', 'text': '공통 제목'}]}
    second = {'elements': [*first['elements'], {'id': 'e00030', 'text': '복구 시간은 4시간 이내', 'loc': {'page': 3}}]}
    with patch.object(D.lab_store, 'list_project_files', return_value=[]), \
            patch.object(D.be_registry.PROJECTS, 'get', return_value={'project_id': 'local', 'draft_job_id': 'd'}), \
            patch.object(D, '_row', return_value={'body_json': json.dumps({'files': files})}), \
            patch.object(D, 'fetch_doc_json', side_effect=[first, second]) as fetch:
        D.resolve_report_paragraphs(report, '6', 'local')
    assert [call.args for call in fetch.call_args_list] == [('6', '9', 'retry/9'), ('6', '10', 'retry/10')]
    assert (unique['fileId'], unique['elementId'], unique['page']) == ('10', 'e00030', 3)
    assert repeated['elementId'] == 'paragraph:1'
    assert direct['elementId'] == 'e00002'


def test_report_scopes_duplicate_quotes_to_original_proposal():
    refs = [{'fileId': fid, 'fileType': 'PROPOSAL', 'quote': '동일 문구', 'elementId': 'paragraph:1'}
            for fid in ('11', '12')]
    files = [{'fileId': ref['fileId'], 'fileType': 'PROPOSAL'} for ref in refs]
    docs = [{'elements': [{'id': 'e1', 'text': '동일 문구', 'loc': {'page': page}}]} for page in (2, 7)]
    with patch.object(D.lab_store, 'list_project_files', return_value=[{'be_file_id': f['fileId']} for f in files]), \
            patch.object(D.be_registry.PROJECTS, 'get', return_value={'project_id': 'local', 'draft_job_id': 'd'}), \
            patch.object(D, '_row', return_value={'body_json': json.dumps({'files': files})}), \
            patch.object(D, 'fetch_doc_json', side_effect=docs):
        D.resolve_report_paragraphs({'questions': [{'evidence': refs}]}, '6', 'local')
    assert [(ref['fileId'], ref['elementId'], ref['page']) for ref in refs] == [('11', 'e1', 2), ('12', 'e1', 7)]
