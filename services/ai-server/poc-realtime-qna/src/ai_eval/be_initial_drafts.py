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
from .ai_records import Table, key, now_seq
from .be_jobs import (JobFailed, _authorized, _error, _json_body, _now, _sha, _submit, _wait_ready,
                      build_file_map, post_to_be)

logger = logging.getLogger('ptssam.be_initial_drafts')
router = APIRouter()

OPTION_GROUPS = ('requiredFields', 'positions', 'genders', 'affinities', 'specialties')
FIELD_NAMES = {
    '사업': 'BUSINESS', '기술': 'TECHNOLOGY', '수행': 'DELIVERY', '재무': 'FINANCE', '운영': 'OPERATIONS',
    '보안': 'SECURITY', '도메인': 'DOMAIN',
}
DEFAULT_TECH_SPECIALTY = '기술 요구 검토'
# 대분야 코드별 선호(직위 키워드, 성별 키워드, 성향 키워드, 고정 세부분야 매칭 키워드)
FIELD_PREFERENCE = {
    'BUSINESS':   (('컨설', '연구', '임원', '팀장'), '남', ('우호', '친화'), ('필요성', '목적', '목표', '성과', '범위', '대상')),
    'TECHNOLOGY': (('산업', '전문가', '실무'),       '남', ('공격', '압박', '도전'), ('아키텍처', '소프트웨어', '데이터', 'AI')),
    'DELIVERY':   (('산업', '전문가', '실무', '팀장'), '여', ('공격', '압박', '도전'), ('일정', '절차', '인력', '자원', '책임', '변경')),
    'FINANCE':    (('교수', '임원'),                 '여', ('중립',),               ('사업비', '비용', '경제성', '원가', '투자')),
    'OPERATIONS': (('발주', '공무', '담당', '팀장'), '남', ('중립',),               ('인수', '전환', '유지', '지원', '교육', '활용', '운영')),
    # 구 코드 하위 호환
    'SECURITY':   (('산업', '전문가', '실무'),       '여', ('공격', '압박', '도전'), ('정보보호', '개인정보', '인증', '네트워크')),
    'DOMAIN':     (('컨설', '연구', '임원'),         '남', ('우호', '친화'),        ('업무 프로세스', '현장', '정책')),
}
ERROR_CODE = re.compile(r'[A-Z][A-Z0-9_]{0,63}')

# 초안 작업 기록 (ai_records → ai_state 문서, PTSD-254). tag = status (재기동 복구 때 QUEUED·RUNNING 을 찾는다)
DRAFT_JOBS = Table('be_draft_jobs')


def _row(job_id: str) -> dict | None:
    return DRAFT_JOBS.get(key(job_id))


def _set(job_id: str, **fields) -> None:
    DRAFT_JOBS.set(key(job_id), updated_at=_now(), **fields)


def status_body(row: dict) -> dict:
    """BE InitialDraftResult shape (status rules enforced by BE applyDraftLookup)."""
    done = row['status'] == 'SUCCEEDED'
    tech = json.loads(row['tech_specialties_json']) if done and row.get('tech_specialties_json') else None
    out = {'jobId': row['job_id'], 'projectId': row['project_id'], 'status': row['status'],
           'errorCode': row['error_code'] if row['status'] == 'FAILED' else None,
           'personas': json.loads(row['personas_json']) if done and row.get('personas_json') else None}
    if tech is not None:
        out['technologySpecialties'] = tech
    return out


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
        row = {'job_id': job_id, 'project_id': str(body['projectId']), 'body_sha256': digest,
               'body_json': json.dumps(body, ensure_ascii=False), 'status': 'QUEUED', 'error_code': None,
               'personas_json': None, 'poc_project_id': None, 'callback_status': None, 'seq': now_seq(),
               'created_at': _now(), 'updated_at': _now()}
        if not DRAFT_JOBS.insert(key(job_id), row):          # 같은 jobId 가 동시에 두 번 오면 먼저 넣은 쪽이 이긴다
            existing = _row(job_id)
            if existing and existing['body_sha256'] != digest:
                return _error(409, 'JOB_ID_CONFLICT')
            return JSONResponse(status_body(existing), 202)
        be_registry.record_draft(str(body['projectId']), job_id, body.get('submittedAt'))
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
    """Parse and index each submitted doc.json separately, keeping its original BE file ID."""
    from .proposals import ProposalSource, create_proposal
    sources = []
    for item in body['files']:
        project_id, file_id = str(body['projectId']), str(item['fileId'])
        doc = fetch(project_id, file_id) if fetch else fetch_doc_json(project_id, file_id, item.get('docJsonKey'))
        field, kind = _KIND_FIELD[item['fileType']]
        sources.append(ProposalSource(kind, field, f'{field}-{file_id}.md',
                                      io.BytesIO(doc_to_markdown(doc).encode('utf-8')), file_id))
    try:
        from .be_evidence import scope_from_request
        return create_proposal(None, f"BE 프로젝트 {body['projectId']}", None, sources,
                               be_scope=scope_from_request(body))
    except ValueError as exc:
        raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', str(exc)) from exc


def resolve_report_paragraphs(report: dict, be_project_id: str, project_id: str) -> None:
    """합성 Markdown의 문단 근거를 같은 유형의 제출 파일 원문에서 유일하게 확인한다."""
    by_kind = {}
    for question in report.get('questions', []):
        refs = [*(question.get('evidence') or []),
                *(claim.get('evidence') for claim in question.get('claimChecks') or [])]
        for ref in refs:
            if ref and re.fullmatch(r'paragraph:[0-9]+', ref.get('elementId') or '') and ref.get('quote'):
                by_kind.setdefault(ref['fileType'], []).append(ref)
    if not by_kind:
        return
    link = be_registry.PROJECTS.get(be_registry.key(be_project_id)) or {}
    if link.get('project_id') != project_id or not link.get('draft_job_id'):
        return
    draft = _row(link['draft_job_id']) or {}
    files = json.loads(draft.get('body_json') or '{}').get('files', [])
    original_ids = {row['be_file_id'] for row in lab_store.list_project_files(project_id) if row.get('be_file_id')}

    def citation_key(ref):
        file_id = ref.get('fileId')
        return ref['quote'], file_id if file_id in original_ids else None

    for kind, refs in by_kind.items():
        matches = {citation_key(ref): [] for ref in refs}
        try:
            for file in files:
                if file['fileType'] != kind:
                    continue
                file_id = str(file['fileId'])
                doc = fetch_doc_json(be_project_id, file_id, file.get('docJsonKey'))
                for element in doc.get('elements', []):
                    text = element.get('text') or ''
                    for (quote, source_id), hits in matches.items():
                        if source_id and source_id != file_id:
                            continue
                        if len(hits) < 2 and element.get('id') and quote in text:
                            hits.append((file_id, element))
        except JobFailed:
            logger.warning('원문 확인 보류 project=%s fileType=%s', be_project_id, kind)
            continue
        for ref in refs:
            hits = matches[citation_key(ref)]
            if len(hits) == 1:
                file_id, element = hits[0]
                loc = element.get('loc') or {}
                ref.update(fileId=file_id, elementId=element['id'], locator=loc.get('locator') or element['id'],
                           page=loc.get('page'), logicalPage=loc.get('logical_page'), bbox=loc.get('bbox'),
                           charStart=None, charEnd=None)


def resolve_project(body: dict) -> str:
    # DB를 초기화하면 BE projectId가 재사용된다. 새 원본 경로가 있는 작업은 등록된 프로젝트의 분석을 가져오지 않는다.
    if any(item.get('docJsonKey') for item in body['files']):
        return materialize_project(body)
    linked = be_registry.project_for(str(body['projectId']))
    if linked:
        proposals = [str(item['fileId']) for item in body['files'] if item['fileType'] == 'PROPOSAL']
        if len(proposals) > 1 and any(file_id not in linked[1] for file_id in proposals):
            return materialize_project(body)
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


_TECH_ITEM_KEYWORDS = (
    '기술', '아키텍처', '시스템', '설계', '구현', '개발', '데이터', 'AI', '인공지능', '모델',
    '성능', '보안', '인증', '권한', '인프라', '클라우드', '연동', 'API', '인터페이스', '테스트', '검증', '품질', '이관',
)

_TECH_SPECIALTY_SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'required': ['specialties'],
    'properties': {
        'specialties': {
            'type': 'array',
            'minItems': 0,
            'maxItems': 6,
            'items': {'type': 'string', 'minLength': 2, 'maxLength': 24},
        }
    },
}

_TECH_SPECIALTY_SYSTEM_PROMPT = (
    '너는 제안서 발표 평가의 기술(TECHNOLOGY) 대분야 심사위원이 선택할 프로젝트 특화 세부분야 라벨 추출기다.\n'
    '규칙:\n'
    '1. 다른 고정 대분야 세부분야(예: 사업비 산정, 인력·자원, 인수·전환, 목표·성과)와 같은 톤과 길이(4~16자 짧은 명사구, 최대 20자)로 작성한다.\n'
    '2. 문장형 표현이나 불필요한 조사·서술어(~의, ~을/를, ~적절성, ~근거, ~여부, ~확인)를 금지한다.\n'
    '3. 입력된 RFP 평가항목·요구사항·기술 분석 내용에 근거해 이 프로젝트에 특화된 핵심 기술·구현·도구·설계 주제 3~6개를 중복 없이 추출한다.\n'
    '4. 입력에 기술·구현·시스템·도구·설계 관련 요구가 전혀 없으면 빈 배열([])을 반환한다.'
)


def _clean_specialty_name(raw: Any, *, max_len: int = 24) -> str:
    text = re.sub(r'\s+', ' ', str(raw or '')).strip(' -·:,./•')
    return text[:max_len].strip()


def _has_tech_context(analysis: dict) -> bool:
    for item in analysis.get('evaluation_items') or []:
        name = str(item.get('name') or item.get('item_name') or item.get('title') or '')
        desc = str(item.get('description') or item.get('criteria') or '')
        if any(kw in name or kw in desc for kw in _TECH_ITEM_KEYWORDS):
            return True
    for judge in analysis.get('judges') or []:
        if judge.get('base_role') != 'TEC':
            continue
        if any(str(t or '').strip() for t in judge.get('focus_topics') or []):
            return True
        if str(judge.get('specialty') or '').strip():
            return True
    return False


def _extract_tech_specialties_llm(analysis: dict, gateway: Any) -> list[str] | None:
    eval_items = [
        {
            'name': str(item.get('name') or item.get('item_name') or item.get('title') or '').strip()[:80],
            'description': str(item.get('description') or item.get('criteria') or '').strip()[:160],
        }
        for item in (analysis.get('evaluation_items') or [])[:15]
        if item.get('name') or item.get('item_name') or item.get('title')
    ]
    requirements = [
        str(item.get('requirement') or '').strip()[:160]
        for item in (analysis.get('crosswalk') or [])[:15]
        if str(item.get('requirement') or '').strip()
    ]
    tec_judges = [
        {
            'specialty': str(j.get('specialty') or '').strip()[:120],
            'focus': str(j.get('focus') or '').strip()[:160],
            'focus_topics': [str(t or '').strip()[:120] for t in (j.get('focus_topics') or [])[:8] if str(t or '').strip()],
        }
        for j in (analysis.get('judges') or [])
        if j.get('base_role') == 'TEC'
    ]
    payload = {
        'evaluation_items': eval_items,
        'rfp_requirements': requirements,
        'tech_judge': tec_judges,
    }
    try:
        gw = gateway
        if gw is None:
            from .bedrock_gateway import configured_gateway
            gw = configured_gateway()
        result = gw.generate_json(
            task='session_updates',
            schema_name='ptssam_tech_specialties',
            schema=_TECH_SPECIALTY_SCHEMA,
            system_prompt=_TECH_SPECIALTY_SYSTEM_PROMPT,
            payload=payload,
            temperature=0.0,
        )
        raw_list = (result.data or {}).get('specialties') if hasattr(result, 'data') else (result or {}).get('specialties')
        if not isinstance(raw_list, list):
            return None
        return [str(item) for item in raw_list]
    except Exception as exc:
        logger.warning('LLM technology specialty extraction failed; falling back to rule-based: %s', exc)
        return None


def extract_technology_specialties(analysis: dict, *, gateway: Any = None, use_llm: bool = True) -> list[dict]:
    """RFP 평가 항목·요구사항·기술 심사위원 분석 결과에서 프로젝트별 짧은 기술 세부분야 후보를 추출한다.
    기술 요구가 전혀 없으면 fallback 1건('기술 요구 검토')을 반환한다."""
    candidates: list[str] = []
    seen: set[str] = set()

    def add(raw: Any) -> None:
        name = _clean_specialty_name(raw)
        key_norm = re.sub(r'\s+', '', name).lower()
        if not name or len(name) < 2 or key_norm in seen:
            return
        seen.add(key_norm)
        candidates.append(name)

    if not _has_tech_context(analysis):
        return [{'ref': 'tech-1', 'name': DEFAULT_TECH_SPECIALTY}]

    llm_names = _extract_tech_specialties_llm(analysis, gateway) if use_llm else None
    if llm_names is not None:
        for name in llm_names:
            add(name)
        if not candidates:
            candidates = [DEFAULT_TECH_SPECIALTY]
        return [{'ref': f'tech-{idx}', 'name': name} for idx, name in enumerate(candidates[:6], start=1)]

    # Fallback: 규칙 기반 추출 (LLM 미설정·장애 시)
    for item in analysis.get('evaluation_items') or []:
        name = _clean_specialty_name(item.get('name') or item.get('item_name') or item.get('title'))
        desc = str(item.get('description') or item.get('criteria') or '')
        if any(kw in name or kw in desc for kw in _TECH_ITEM_KEYWORDS):
            add(name)

    for judge in analysis.get('judges') or []:
        if judge.get('base_role') != 'TEC':
            continue
        for topic in judge.get('focus_topics') or []:
            add(topic)
        add(judge.get('specialty'))

    if not candidates:
        candidates = [DEFAULT_TECH_SPECIALTY]

    return [{'ref': f'tech-{idx}', 'name': name} for idx, name in enumerate(candidates[:6], start=1)]


def _pick_fixed_specialties(specialties: list[dict], wanted: str, keywords: tuple[str, ...]) -> list[str]:
    """고정 대분야는 BE가 전달한 options.specialties ID 목록에서만 선택한다(임의 생성 금지)."""
    picked: list[str] = []
    seen: set[str] = set()

    def push(opt: dict | None) -> None:
        if not opt or opt.get('id') is None:
            return
        sid = str(opt['id'])
        if sid not in seen:
            seen.add(sid)
            picked.append(sid)

    for opt in specialties:
        name = str(opt.get('name') or '').strip()
        if name and (name in wanted or wanted in name):
            push(opt)
    for kw in keywords:
        for opt in specialties:
            if kw in str(opt.get('name') or ''):
                push(opt)
                break
        if len(picked) >= 2:
            break
    if not picked and specialties:
        push(specialties[0])
    return picked[:2]


def build_drafts_bundle(analysis: dict, options: dict) -> dict:
    """RFP 기반 기술 세부분야 후보와 필수 대분야별 5인 초안을 함께 생성한다."""
    judges = {judge.get('base_role'): judge for judge in analysis.get('judges') or []}
    required = options.get('requiredFields') or []
    if not required:
        raise JobFailed('PERSONA_DRAFT_INVALID', 'no requiredFields in options')

    tech_specialties = extract_technology_specialties(analysis)
    drafts = []
    for field in required:
        code = FIELD_NAMES.get(str(field.get('name') or '').strip())
        role = be_contract.FIELD_ROLE.get(code) if code else None
        judge = judges.get(role) if role else None
        if not judge:
            raise JobFailed('PERSONA_DRAFT_INVALID', f"no judge for required field {field.get('name')!r}")
        positions, gender_kw, affinity_kws, specialty_kws = FIELD_PREFERENCE[code]
        position = _pick(options.get('positions') or [], positions) or (options.get('positions') or [None])[0]
        gender = _pick(options.get('genders') or [], gender_kw) or (options.get('genders') or [None])[0]
        affinity = _pick(options.get('affinities') or [], affinity_kws) or (options.get('affinities') or [None])[0]
        if not (position and gender and affinity):
            raise JobFailed('PERSONA_DRAFT_INVALID', 'positions/genders/affinities options are empty')

        specialties = [s for s in options.get('specialties') or [] if str(s.get('fieldId')) == str(field['id'])]
        wanted = ' '.join(filter(None, [str(judge.get('specialty') or ''), str(judge.get('focus') or ''),
                                        ' '.join(str(t) for t in judge.get('focus_topics') or [])]))
        if code == 'TECHNOLOGY':
            tech_refs = [item['ref'] for item in tech_specialties[:2]]
            legacy_spec = _pick_fixed_specialties(specialties, wanted, specialty_kws) if specialties else []
            drafts.append({
                'name': (str(judge.get('name') or role).strip() or role)[:40],
                'positionId': str(position['id']), 'fieldId': str(field['id']),
                'specialtyId': legacy_spec[0] if legacy_spec else None,
                'specialtyIds': [],
                'technologySpecialtyRefs': tech_refs,
                'genderId': str(gender['id']), 'affinityId': str(affinity['id']),
            })
        else:
            picked_ids = _pick_fixed_specialties(specialties, wanted, specialty_kws)
            drafts.append({
                'name': (str(judge.get('name') or role).strip() or role)[:40],
                'positionId': str(position['id']), 'fieldId': str(field['id']),
                'specialtyId': picked_ids[0] if picked_ids else None,
                'specialtyIds': picked_ids,
                'technologySpecialtyRefs': [],
                'genderId': str(gender['id']), 'affinityId': str(affinity['id']),
            })
    return {'technologySpecialties': tech_specialties, 'personas': drafts}


def build_drafts(analysis: dict, options: dict) -> list[dict]:
    """One BE PersonaDraft per required field (backward-compatible wrapper)."""
    return build_drafts_bundle(analysis, options)['personas']


def initial_specialty_names(be_project_id: str) -> dict[str, frozenset[str]]:
    """최초 초안 작업이 BE에 등록한 대분야별 세부분야 이름 집합을 반환한다(순서 무관 비교용)."""
    target = str(be_project_id or '').strip()
    if not target:
        return {}
    rows = [
        row for row in DRAFT_JOBS.list(tag='SUCCEEDED')
        if str(row.get('be_project_id') or '') == target and row.get('personas_json')
    ]
    if not rows:
        return {}
    latest = max(rows, key=lambda r: int(r.get('seq') or 0))
    try:
        body = json.loads(latest.get('body_json') or '{}')
        personas = json.loads(latest.get('personas_json') or '[]')
        tech_specs = json.loads(latest.get('tech_specialties_json') or '[]')
    except (TypeError, ValueError):
        return {}

    options = body.get('options') or {}
    field_code_by_id = {
        str(f.get('id')): FIELD_NAMES.get(str(f.get('name') or '').strip())
        for f in options.get('requiredFields') or []
        if f.get('id') is not None
    }
    spec_name_by_id = {
        str(s.get('id')): str(s.get('name') or '').strip()
        for s in options.get('specialties') or []
        if s.get('id') is not None
    }
    tech_name_by_ref = {
        str(t.get('ref')): str(t.get('name') or '').strip()
        for t in tech_specs
        if isinstance(t, dict) and t.get('ref')
    }

    def norm(text: str) -> str:
        return ' '.join(str(text or '').split()).lower()

    result: dict[str, frozenset[str]] = {}
    for draft in personas:
        code = field_code_by_id.get(str(draft.get('fieldId')))
        if not code:
            continue
        names: list[str] = []
        for ref in draft.get('technologySpecialtyRefs') or []:
            name = tech_name_by_ref.get(str(ref))
            if name:
                names.append(norm(name))
        if not names:
            ids = list(draft.get('specialtyIds') or [])
            if not ids and draft.get('specialtyId') is not None:
                ids = [draft['specialtyId']]
            for sid in ids:
                name = spec_name_by_id.get(str(sid))
                if name:
                    names.append(norm(name))
        if names:
            result[code] = frozenset(names)
    return result


def recover_draft_jobs() -> None:
    # 실행 중에 끊긴 작업은 실패로 둔다(BE 가 다시 보낸다). 아직 시작 전인 작업은 다시 큐에 넣는다.
    for row in DRAFT_JOBS.list(tag='RUNNING'):
        DRAFT_JOBS.set(key(row['job_id']), when=lambda r: r['status'] == 'RUNNING', status='FAILED',
                       error_code='AI_JOB_INTERRUPTED', personas_json=None, tech_specialties_json=None, updated_at=_now())
    for row in sorted(DRAFT_JOBS.list(tag='QUEUED'), key=lambda r: r.get('seq') or 0):
        _submit(run_draft_job, row['job_id'])


def run_draft_job(job_id: str) -> dict:
    claimed = DRAFT_JOBS.set(key(job_id), when=lambda r: r['status'] == 'QUEUED', status='RUNNING', updated_at=_now())
    row = _row(job_id)
    if not claimed:
        return status_body(row) if row else {}
    body = json.loads(row['body_json'])
    try:
        project_id = row.get('poc_project_id') or resolve_project(body)
        file_map = build_file_map(body['files'], lab_store.list_project_files(project_id))
        _set(job_id, poc_project_id=project_id)
        bundle = build_drafts_bundle(_wait_ready(project_id, draft_job_id=job_id), body['options'])
        drafts = bundle['personas']
        tech_specs = bundle['technologySpecialties']
        callback = {'jobId': job_id, 'technologySpecialties': tech_specs, 'personas': drafts}
        errors = be_contract.validate('registerInitialPersonaSetRequest', callback)
        if errors:
            raise JobFailed('PERSONA_DRAFT_INVALID', '; '.join(errors[:5]))
        if not be_registry.link_project_for_draft(str(body['projectId']), job_id, project_id, file_map):
            raise JobFailed('PERSONA_DRAFT_SUPERSEDED', 'newer draft already accepted')
        _set(job_id, status='SUCCEEDED', error_code=None,
             personas_json=json.dumps(drafts, ensure_ascii=False),
             tech_specialties_json=json.dumps(tech_specs, ensure_ascii=False))
        if os.environ.get('PTSSAM_BE_DRAFT_CALLBACK', 'on').strip().lower() not in ('0', 'off', 'false', 'no'):
            status_code = post_to_be(f"/internal/project/{body['projectId']}/personas/initial", callback)
            _set(job_id, callback_status=str(status_code) if status_code is not None else 'SKIPPED')
            if status_code is not None and 400 <= status_code < 500 and status_code not in (408, 409, 429):
                # BE rejected the drafts: GET would return the same rejected list, so fail the job instead.
                _set(job_id, status='FAILED', error_code='PERSONA_DRAFT_REJECTED',
                     personas_json=None, tech_specialties_json=None)
    except JobFailed as exc:
        code = exc.code if ERROR_CODE.fullmatch(exc.code or '') else 'INTERNAL_ERROR'
        logger.warning('draft job %s failed: %s', job_id, code)
        _set(job_id, status='FAILED', error_code=code, personas_json=None, tech_specialties_json=None)
    except Exception:
        logger.exception('draft job %s crashed', job_id)
        _set(job_id, status='FAILED', error_code='INTERNAL_ERROR', personas_json=None, tech_specialties_json=None)
    return status_body(_row(job_id))
