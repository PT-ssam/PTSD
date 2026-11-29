"""최초 심사위원 초안 작업 — 조직 BE(develop, PR #39) `DocumentJobDispatcher`가 부르는 내부 API.

  POST /internal/initial-persona-draft-jobs          202 접수(같은 본문 재전송 202, 다른 본문 409, 형식 오류 422)
  GET  /internal/initial-persona-draft-jobs/{jobId}  {jobId, projectId, status, errorCode, personas}  (BE가 주기적으로 조회)

BE 흐름(develop 기준): 파일별 파싱(`file-parsing-jobs`) → 파일별 임베딩(`file-embedding-jobs`) → 제출 파일 전부 임베딩
성공 → 이 작업 → 초안 5명 등록 → BE가 `persona-generation-jobs`를 만든다.

요청(BE `InitialDraftRequest`):
  {jobId, projectId, files:[{fileId, fileType, embeddingJobId, docJsonKey?}],
   options:{requiredFields:[{id,name}], positions:[{id,name}], genders:[{id,name}], affinities:[{id,name}],
            specialties:[{id,name,fieldId}]}}
결과(BE `InitialDraftResult`): status QUEUED|RUNNING → personas·errorCode null / SUCCEEDED → personas 필수, errorCode null /
  FAILED → errorCode `[A-Z][A-Z0-9_]{0,63}` 필수, personas null.
  personas[] = BE `PersonaDraft` {name, positionId, fieldId, specialtyId|null, genderId, affinityId} — 선택지의 **id**.
선택지에는 code가 없고 id·name만 오므로 이름으로 맞춘다(BE 시드: 분야 재무·기술·보안·도메인·운영, 성별 남성·여성).

결과를 GET으로만 주면 BE가 다음 조회 주기(최대 1분)에 가져간다. PTSSAM_BE_BASE_URL이 있으면 성공 즉시
`POST /api/internal/project/{projectId}/personas/initial {personas}`로도 보낸다(BE가 같은 초안을 멱등 처리, 200).

문서 원본: PoC 분석이 필요하다. 순서대로 찾는다.
  1) be_registry에 연결된 PoC 프로젝트(이미 분석됨)
  2) 요청의 확장 필드 `pocProjectId`(로컬 실행용)
  3) 파싱 결과 doc.json → PoC 프로젝트를 새로 만들어 에이전트 분석(파일 kind별 md로 변환)
     docJsonKey가 있으면 그 위치, 기존 작업은 `projects/{projectId}/files/{fileId}/file-jobs/v1/parsed/doc.json`.
     읽는 곳: PTSSAM_DOCJSON_DIR(로컬 폴더, 같은 상대 경로) → 없으면 S3(PTSSAM_S3_BUCKET, boto3 필요)
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..file_jobs.keys import document_key, valid_document_key
from . import be_contract, be_registry, lab_store
from .be_jobs import (JobFailed, _authorized, _db, _error, _json_body, _now, _sha, _submit, _wait_ready,
                      build_file_map, post_to_be)

logger = logging.getLogger('ptssam.be_initial_drafts')
router = APIRouter()

OPTION_GROUPS = ('requiredFields', 'positions', 'genders', 'affinities', 'specialties')
FIELD_NAMES = {'재무': 'FINANCE', '기술': 'TECHNOLOGY', '보안': 'SECURITY', '도메인': 'DOMAIN', '운영': 'OPERATIONS'}
# 역할별 선호(직위 키워드, 성별 키워드, 성향 키워드) — PoC 위원에는 이 속성이 없어서 02 2.6 예시 분포를 쓴다
# role → (position keywords, gender keyword, affinity keywords, default specialty keywords)
# Positions cover both the 11/23 seed (교수/발주기관 담당자/산업계 전문가/…) and the 032 seed (실무진/팀장/임원/대학교수).
PREFERENCE = {'TEC': (('산업', '전문가', '실무'), '남', ('공격', '압박', '도전'), ('아키텍처', '소프트웨어', '데이터')),
              'BIZ': (('교수',), '여', ('중립',), ('사업비', '원가', '투자')),
              'OPS': (('발주', '공무', '담당', '팀장'), '남', ('중립',), ('유지보수', '서비스 운영', '장애')),
              'QSS': (('산업', '전문가', '실무'), '여', ('공격', '압박', '도전'), ('정보보호', '개인정보', '인증')),
              'PRF': (('컨설', '연구', '임원'), '남', ('우호', '친화'), ('업무 프로세스', '현장', '정책'))}
ERROR_CODE = re.compile(r'[A-Z][A-Z0-9_]{0,63}')

_SCHEMA = '''
CREATE TABLE IF NOT EXISTS ai_be_draft_jobs (
    job_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, body_sha256 TEXT NOT NULL, body_json TEXT NOT NULL,
    status TEXT NOT NULL, error_code TEXT, personas_json TEXT, poc_project_id TEXT, callback_status TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
'''


def _ddb():
    db = _db()
    db.executescript(_SCHEMA)
    return db


def _row(job_id: str) -> dict | None:
    with _ddb() as db:
        row = db.execute('SELECT * FROM ai_be_draft_jobs WHERE job_id=?', (job_id,)).fetchone()
    return dict(row) if row else None


def _set(job_id: str, **fields) -> None:
    fields['updated_at'] = _now()
    with _ddb() as db:
        db.execute(f"UPDATE ai_be_draft_jobs SET {','.join(f'{k}=?' for k in fields)} WHERE job_id=?",
                   (*fields.values(), job_id))


def status_body(row: dict) -> dict:
    """BE InitialDraftResult shape (status rules enforced by BE applyDraftLookup)."""
    done = row['status'] == 'SUCCEEDED'
    return {'jobId': row['job_id'], 'projectId': row['project_id'], 'status': row['status'],
            'errorCode': row['error_code'] if row['status'] == 'FAILED' else None,
            'personas': json.loads(row['personas_json']) if done and row.get('personas_json') else None}


# ---------------------------------------------------------------- HTTP

@router.post('/internal/initial-persona-draft-jobs')
async def accept(request: Request):
    if not _authorized(request):
        return _error(401, 'UNAUTHORIZED')
    body = await _json_body(request)
    errors = be_contract.validate('initialDraftJobRequest', body)
    if errors:
        return _error(422, 'INVALID_REQUEST', errors[:20])
    for file in body['files']:
        if 'docJsonKey' in file and not valid_document_key(body['projectId'], file['fileId'], file['docJsonKey']):
            return _error(422, 'INVALID_DOC_KEY')
    job_id, digest = body['jobId'], _sha(body)
    try:
        existing = _row(job_id)
        if existing:
            if existing['body_sha256'] != digest:
                return _error(409, 'JOB_ID_CONFLICT')
            return JSONResponse(status_body(existing), 202)
        with _ddb() as db:
            db.execute('INSERT INTO ai_be_draft_jobs (job_id, project_id, body_sha256, body_json, status, created_at, '
                       'updated_at) VALUES (?,?,?,?,?,?,?)',
                       (job_id, body['projectId'], digest, json.dumps(body, ensure_ascii=False), 'QUEUED', _now(), _now()))
    except Exception:
        logger.exception('draft job store unavailable')
        return _error(503, 'UNAVAILABLE')
    _submit(run_draft_job, job_id)
    return JSONResponse(status_body(_row(job_id)), 202)


@router.get('/internal/initial-persona-draft-jobs/{job_id}')
async def status(job_id: str, request: Request):
    if not _authorized(request):
        return _error(401, 'UNAUTHORIZED')
    row = _row(job_id)
    if not row:
        return _error(404, 'JOB_NOT_FOUND')
    return JSONResponse(status_body(row), 200)


# ---------------------------------------------------------------- doc.json → PoC project

def doc_json_key(be_project_id: str, file_id: str) -> str:
    return document_key(be_project_id, file_id)


def fetch_doc_json(be_project_id: str, file_id: str, key: str | None = None) -> dict:
    """Local folder (PTSSAM_DOCJSON_DIR) first, then S3. Raises JobFailed PARSED_DOCUMENT_NOT_FOUND."""
    key = key or doc_json_key(be_project_id, file_id)
    local = os.environ.get('PTSSAM_DOCJSON_DIR', '').strip()
    if local:
        path = Path(local).expanduser() / key
        if path.is_file():
            return json.loads(path.read_text(encoding='utf-8'))
    bucket = os.environ.get('PTSSAM_S3_BUCKET', '').strip()
    if not bucket:
        raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', f'{key}: no PTSSAM_DOCJSON_DIR file and no PTSSAM_S3_BUCKET')
    try:
        import boto3  # type: ignore[import-not-found]
    except ImportError as exc:
        raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', 'boto3 not installed for S3 doc.json') from exc
    kwargs = {k: v for k, v in (('endpoint_url', os.environ.get('PTSSAM_S3_ENDPOINT_URL', '').strip()),
                                 ('region_name', os.environ.get('PTSSAM_S3_REGION', '').strip()
                                  or os.environ.get('AWS_REGION', '').strip())) if v}
    try:
        obj = boto3.client('s3', **kwargs).get_object(Bucket=bucket, Key=key)
        return json.loads(obj['Body'].read().decode('utf-8'))
    except Exception as exc:
        raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', f'{key}: {type(exc).__name__}') from exc


def doc_to_markdown(doc: dict) -> str:
    """ptssam.parse/v1 elements → markdown. Page markers keep the page in PoC locators' neighbourhood."""
    lines, page = [], None
    for element in doc.get('elements') or []:
        loc = element.get('loc') or {}
        current = loc.get('logical_page') or loc.get('page')
        if current and current != page:
            page = current
            lines.append(f'\n[p.{page}]')
        text = str(element.get('text') or element.get('markdown') or element.get('caption') or '').strip()
        if not text:
            continue
        kind = element.get('type')
        if kind == 'heading':
            lines.append('\n' + '#' * min(6, int(element.get('level') or 1)) + ' ' + text)
        elif kind == 'list_item':
            lines.append('- ' + text)
        elif kind == 'figure':
            lines.append(f'[그림] {text}')
        else:
            lines.append(text)
    return '\n'.join(lines).strip() + '\n'


_KIND_FIELD = {'RFP': ('rfp', 'RFP'), 'PROPOSAL': ('proposal', 'PROPOSAL'),
               'EXPECTED_QA': ('expected_qa', 'EXPECTED_QA'), 'ADDITIONAL': ('presentation', 'PRESENTATION')}


def materialize_project(body: dict, fetch: Callable[[str, str], dict] | None = None) -> str:
    """Create a PoC proposal from the files' doc.json (one md per kind; several RFPs are joined) and start the
    agent analysis. Returns the PoC project id."""
    from .proposals import create_proposal
    texts: dict[str, list[str]] = {}
    for item in body['files']:
        project_id, file_id = str(body['projectId']), str(item['fileId'])
        doc = fetch(project_id, file_id) if fetch else fetch_doc_json(project_id, file_id, item.get('docJsonKey'))
        texts.setdefault(item['fileType'], []).append(doc_to_markdown(doc))
    sources = {}
    for be_kind, parts in texts.items():
        field, kind = _KIND_FIELD.get(be_kind, (None, None))
        if not field:
            continue
        data = '\n\n---\n\n'.join(parts).encode('utf-8')
        sources[kind] = (field, f'{field}.md', io.BytesIO(data))
    try:
        return create_proposal(None, f"BE 프로젝트 {body['projectId']}", None, sources)
    except ValueError as exc:
        raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', str(exc)) from exc


def resolve_project(body: dict) -> str:
    # DB를 초기화하면 BE projectId가 재사용된다. 새 원본 경로가 있는 작업은 등록된 프로젝트의 분석을 가져오지 않는다.
    if any(item.get('docJsonKey') for item in body['files']):
        return materialize_project(body)
    linked = be_registry.project_for(str(body['projectId']))
    if linked:
        return linked[0]
    if body.get('pocProjectId'):
        return str(body['pocProjectId'])
    return materialize_project(body)


# ---------------------------------------------------------------- drafts

def _pick(options: list[dict], keywords) -> dict | None:
    for keyword in ([keywords] if isinstance(keywords, str) else keywords):
        for option in options:
            if keyword in str(option.get('name') or ''):
                return option
    return None


def build_drafts(analysis: dict, options: dict) -> list[dict]:
    """One BE PersonaDraft per required field, from the composer's panel (judge with the matching base_role)."""
    judges = {judge.get('base_role'): judge for judge in analysis.get('judges') or []}
    required = options.get('requiredFields') or []
    if not required:
        raise JobFailed('PERSONA_DRAFT_INVALID', 'no requiredFields in options')
    drafts = []
    for field in required:
        code = FIELD_NAMES.get(str(field.get('name') or '').strip())
        role = next((r for r, f in be_contract.ROLE_FIELD.items() if f == code), None)
        judge = judges.get(role)
        if not judge:
            raise JobFailed('PERSONA_DRAFT_INVALID', f"no judge for required field {field.get('name')!r}")
        positions, gender_kw, affinity_kws, specialty_kws = PREFERENCE[role]
        position = _pick(options.get('positions') or [], positions) or (options.get('positions') or [None])[0]
        gender = _pick(options.get('genders') or [], gender_kw) or (options.get('genders') or [None])[0]
        affinity = _pick(options.get('affinities') or [], affinity_kws) or (options.get('affinities') or [None])[0]
        if not (position and gender and affinity):
            raise JobFailed('PERSONA_DRAFT_INVALID', 'positions/genders/affinities options are empty')
        specialties = [s for s in options.get('specialties') or [] if str(s.get('fieldId')) == str(field['id'])]
        wanted = str(judge.get('specialty') or judge.get('name') or '')
        specialty = (next((s for s in specialties if s.get('name') and (s['name'] in wanted or wanted in s['name'])), None)
                     or _pick(specialties, specialty_kws))
        drafts.append({'name': (str(judge.get('name') or role).strip() or role)[:40],
                       'positionId': str(position['id']), 'fieldId': str(field['id']),
                       'specialtyId': str(specialty['id']) if specialty else None,
                       'genderId': str(gender['id']), 'affinityId': str(affinity['id'])})
    return drafts


def recover_draft_jobs() -> None:
    with _ddb() as db:
        db.execute("""
            UPDATE ai_be_draft_jobs SET status='FAILED', error_code='AI_JOB_INTERRUPTED',
                personas_json=NULL, updated_at=?
            WHERE status='RUNNING'
            """, (_now(),))
        queued = db.execute("SELECT job_id FROM ai_be_draft_jobs WHERE status='QUEUED' ORDER BY created_at").fetchall()
    for job in queued:
        _submit(run_draft_job, job['job_id'])


def run_draft_job(job_id: str) -> dict:
    with _ddb() as db:
        claimed = db.execute("""
            UPDATE ai_be_draft_jobs SET status='RUNNING', updated_at=? WHERE job_id=? AND status='QUEUED'
            """, (_now(), job_id)).rowcount
    row = _row(job_id)
    if not claimed:
        return status_body(row) if row else {}
    body = json.loads(row['body_json'])
    try:
        project_id = row.get('poc_project_id') or resolve_project(body)
        file_map = build_file_map(body['files'], lab_store.list_project_files(project_id))
        _set(job_id, poc_project_id=project_id)
        drafts = build_drafts(_wait_ready(project_id), body['options'])
        callback = {'jobId': job_id, 'personas': drafts}
        errors = be_contract.validate('registerInitialPersonaSetRequest', callback)
        if errors:
            raise JobFailed('PERSONA_DRAFT_INVALID', '; '.join(errors[:5]))
        if not be_registry.link_project_for_draft(str(body['projectId']), job_id, project_id, file_map):
            raise JobFailed('PERSONA_DRAFT_SUPERSEDED', 'newer draft already accepted')
        _set(job_id, status='SUCCEEDED', error_code=None, personas_json=json.dumps(drafts, ensure_ascii=False))
        if os.environ.get('PTSSAM_BE_DRAFT_CALLBACK', 'on').strip().lower() not in ('0', 'off', 'false', 'no'):
            status_code = post_to_be(f"/internal/project/{body['projectId']}/personas/initial", callback)
            _set(job_id, callback_status=str(status_code) if status_code is not None else 'SKIPPED')
            if status_code is not None and 400 <= status_code < 500 and status_code not in (408, 409, 429):
                # BE rejected the drafts: GET would return the same rejected list, so fail the job instead.
                _set(job_id, status='FAILED', error_code='PERSONA_DRAFT_REJECTED', personas_json=None)
    except JobFailed as exc:
        logger.warning('draft job %s failed: %s', job_id, exc)
        code = exc.code if ERROR_CODE.fullmatch(exc.code or '') else 'INTERNAL_ERROR'
        _set(job_id, status='FAILED', error_code=code, personas_json=None)
    except Exception:
        logger.exception('draft job %s crashed', job_id)
        _set(job_id, status='FAILED', error_code='INTERNAL_ERROR', personas_json=None)
    return status_body(_row(job_id))
