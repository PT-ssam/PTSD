"""BE 연동 1 (P-05): 프로젝트 분석 작업 + 페르소나 생성 작업 — BE 디스패처가 부르는 내부 API.

  POST /internal/document-jobs                       02 2.5 (프로젝트 분석) → 성공 콜백(옛 흐름, 초안은 보내지 않음)
  GET  /internal/document-jobs/{jobId}               02 2.5 GET 복구 {jobId, status, errorCode}
  POST /internal/persona-generation-jobs             02 5.2 (멱등 키 = (jobId, attemptNo))
  GET  /internal/persona-generation-jobs/{jobId}     02 5.3 GET 복구 (?attemptNo=n, 없으면 최신 시도)

콜백 본문은 contracts/be_ai_v1_1.json(계약 v1.2)으로 검증한 뒤 보낸다. 조직 develop BE의 콜백 DTO가
질문을 객체 `{text, priority, ...}`로 받는다(PR #42, 나머지 필드는 questions.metadata JSONB). **질문 객체가 기본**이고
(be_contract.generated_question = 02 5.4 + meta), 새 형식이 배포되지 않은 BE면 PTSSAM_BE_QUESTIONS_AS_OBJECTS=off 로
문자열만 보내고 객체는 작업 기록 저장소 `question_meta`에 (personaId, sha256(text))로 둔다.
최초 위원 초안은 새 BE 흐름의 `initial-persona-draft-jobs`(be_initial_drafts.py)가 맡는다. document-jobs는 옛 흐름
(파일 id 없는 프로젝트 작업)용으로 남겨 두고 분석 완료 콜백만 보낸다.

인증: BE→AI는 `Authorization: Bearer` — DOCUMENT_JOB_DISPATCH_TOKEN(02 1.1 통일안) 또는 PTSSAM_INTERNAL_TOKEN 중
설정된 값과 비교한다. 둘 다 비어 있으면 검사하지 않는다(로컬 개발). AI→BE 콜백은 DOCUMENT_JOB_CALLBACK_TOKEN 또는
PTSSAM_BE_CALLBACK_TOKEN, 주소는 `${PTSSAM_BE_BASE_URL}/api/internal/...`. PTSSAM_BE_BASE_URL이 비어 있으면 콜백을
보내지 않고 결과만 저장한다(GET 복구로 가져갈 수 있음).

PoC 한계(정직하게):
- 분석 작업은 PoC가 이미 분석한 프로젝트를 쓴다. BE `storageKey`(S3)에서 원본을 내려받아 파싱하는 경로는 조직 저장소
  `file_jobs`의 몫이라 여기엔 없다. BE projectId ↔ PoC project id는 be_registry로 연결하고, 처음이면 요청 본문의
  `pocProjectId`(로컬 실행용 확장 필드)로 연결한다. 연결도 없고 PoC 분석도 없으면 `FAILED PARSED_DOCUMENT_NOT_FOUND`.
- PoC 분석이 아직 ANALYZING이면 PTSSAM_BE_ANALYSIS_WAIT_SEC(기본 1200=20분) 동안 기다린다. 그 뒤 `ANALYSIS_TIMEOUT`.
- 페르소나 6~8번째(같은 분야 중복)는 같은 위원 에이전트의 질문을 쓰되, BE `questions.ai_question_ref UNIQUE`를
  지키려고 questionRef를 personaId로 다시 만든다(uuid5).
- 02 5.6 부분 재생성: `regenerate:false` 위원은 결과에서 뺀다(문맥 사용은 PoC 질문 풀이 이미 위원별이라 생략).
"""
from __future__ import annotations

import contextvars
from functools import partial
import hashlib
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .expected_qa import EXPECTED_QA_FORMAT_INVALID
from . import be_chunk_search, be_contract, be_evidence, be_registry, field_data, lab_store, prep_progress
from .agent_loop import flag_on
from .ai_records import Table, key, now_seq

logger = logging.getLogger('ptssam.be_jobs')
router = APIRouter()

FIELD_ROLE = dict(be_contract.FIELD_ROLE)   # BUSINESS→PRF, TECHNOLOGY→TEC, DELIVERY→QSS, FINANCE→BIZ, OPERATIONS→OPS (+구 코드)
# PoC panel order (agent_prompts.BASE_ROLES ↔ JUDGE_KEYS): J1 BIZ · J2 TEC · J3 OPS · J4 QSS · J5 PRF. The judge is found by
# its base_role, never by key (keys are positional; base_role is what the composer assigned).
VOICES = {'MALE': ('ash', 'cedar'), 'FEMALE': ('marin', 'coral', 'sage')}
ATTITUDES = ('FRIENDLY', 'NEUTRAL', 'CHALLENGING')
ACTIVE = ('QUEUED', 'RUNNING')

# 작업 기록 (ai_records → ai_state 문서, PTSD-254). tag = status (재기동 복구 때 QUEUED·RUNNING 을 찾는다)
PERSONA_JOBS = Table('be_persona_jobs')          # key = jobId:attemptNo(6자리) → 같은 작업의 시도가 순서대로 나열된다
DOCUMENT_JOBS = Table('be_document_jobs')
QUESTION_META = Table('question_meta', tag_of=lambda row: None)


def _persona_key(job_id: str, attempt_no: int) -> str:
    return key(job_id, f'{int(attempt_no):06d}')


class JobFailed(Exception):
    def __init__(self, code: str, detail: str = ''):
        super().__init__(f'{code}: {detail}' if detail else code)
        self.code = code


# ---------------------------------------------------------------- infra (patched in tests)

def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


_executor: ThreadPoolExecutor | None = None


def _submit(fn: Callable[..., Any], *args) -> None:
    """Background execution (BE gives us 3 s to answer 202). Tests replace this with a direct call."""
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=int(os.environ.get('PTSSAM_BE_JOB_WORKERS', '2') or 2),
                                       thread_name_prefix='be-job')
    _executor.submit(_guard, fn, *args)


def _guard(fn, *args) -> None:
    try:
        fn(*args)
    except Exception:
        logger.exception('BE job %s crashed', getattr(fn, '__name__', fn))


_sleep = time.sleep


def http_post(url: str, body: dict, headers: dict[str, str], timeout: float = 10.0) -> int:
    """POST JSON → HTTP status (0 = network error). Replaced by a fake in tests."""
    data = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    req = urllib.request.Request(url, data=data, method='POST',
                                 headers={'Content-Type': 'application/json', **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0


def _env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, '').strip()
        if value:
            return value
    return ''


def _flag(name: str) -> bool:
    return os.environ.get(name, '').strip().lower() in ('1', 'on', 'true', 'yes')


def objects_enabled() -> bool:
    """PTSSAM_BE_QUESTIONS_AS_OBJECTS (default on since BE PR #42)."""
    return os.environ.get('PTSSAM_BE_QUESTIONS_AS_OBJECTS', 'on').strip().lower() not in ('0', 'off', 'false', 'no')


def http_get_json(url: str, headers: dict[str, str], timeout: float = 5.0) -> tuple[int, Any]:
    """GET JSON → (status, body|None); status 0 = network error. Replaced by a fake in tests."""
    req = urllib.request.Request(url, method='GET', headers={'Accept': 'application/json', **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8') or 'null')
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, None


def get_from_be(path: str) -> tuple[int, Any] | None:
    """AI→BE GET with the worker service token (BE app.document-jobs.callback-token). None when no base URL."""
    base = _env('PTSSAM_BE_BASE_URL')
    if not base:
        return None
    token = _env('DOCUMENT_JOB_CALLBACK_TOKEN', 'PTSSAM_BE_CALLBACK_TOKEN')
    return http_get_json(base.rstrip('/') + '/api' + path, {'Authorization': f'Bearer {token}'} if token else {})


def post_to_be(path: str, body: dict) -> int | None:
    """AI→BE call with 02 1.2 retry (5xx·408·429·network: 2,4,8… ≤60 s, PTSSAM_BE_CALLBACK_RETRIES times; 4xx stop).
    Returns the final status, or None when PTSSAM_BE_BASE_URL is unset (nothing sent)."""
    base = _env('PTSSAM_BE_BASE_URL')
    if not base:
        logger.warning('PTSSAM_BE_BASE_URL unset; not calling BE %s', path)
        return None
    token = _env('DOCUMENT_JOB_CALLBACK_TOKEN', 'PTSSAM_BE_CALLBACK_TOKEN')
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    url = base.rstrip('/') + '/api' + path
    retries = int(os.environ.get('PTSSAM_BE_CALLBACK_RETRIES', '6') or 6)
    status = 0
    for attempt in range(retries + 1):
        status = http_post(url, body, headers)
        if 200 <= status < 300 or (400 <= status < 500 and status not in (408, 429)):
            return status
        if attempt < retries:
            _sleep(min(60, 2 ** (attempt + 1)))
    return status


def _error(status: int, code: str, details: list | None = None) -> JSONResponse:
    body: dict = {'error': {'code': code}}
    if details:
        body['error']['details'] = details[:20]
    return JSONResponse(body, status_code=status)


def _authorized(request: Request) -> bool:
    expected = _env('DOCUMENT_JOB_DISPATCH_TOKEN', 'PTSSAM_INTERNAL_TOKEN')
    if not expected:
        return True
    header = request.headers.get('authorization', '')
    return header.startswith('Bearer ') and secrets.compare_digest(header[7:].strip(), expected)


async def _json_body(request: Request) -> Any:
    try:
        return await request.json()
    except Exception:
        return None


def _sha(body: Any) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


# ---------------------------------------------------------------- persona-generation-jobs (02 5)

def _attempts(job_id: str) -> list[dict]:
    rows = PERSONA_JOBS.list(prefix=key(job_id) + ':')
    return sorted((row for row in rows if row['job_id'] == job_id), key=lambda row: row['attempt_no'])


def _persona_row(job_id: str, attempt_no: int | None = None) -> dict | None:
    if attempt_no is None:
        attempts = _attempts(job_id)
        return attempts[-1] if attempts else None
    return PERSONA_JOBS.get(_persona_key(job_id, attempt_no))


def latest_attempt(job_id: str) -> int:
    attempts = _attempts(job_id)
    return int(attempts[-1]['attempt_no']) if attempts else 0


_latest_attempt = latest_attempt


def _set_persona(job_id: str, attempt_no: int, **fields) -> bool:
    return PERSONA_JOBS.set(_persona_key(job_id, attempt_no), updated_at=_now(), **fields)


def persona_status_body(row: dict) -> dict:
    """GET body: running → result fields null (BE rejects anything else), finished → callback body + jobId."""
    if row['status'] in ACTIVE:
        return {'jobId': row['job_id'], 'attemptNo': row['attempt_no'], 'status': row['status'],
                'basePromptVersion': None, 'personas': None, 'errorCode': None}
    return {**json.loads(row['result_json']), 'jobId': row['job_id']}


@router.post('/internal/persona-generation-jobs')
async def accept_persona_job(request: Request):
    if not _authorized(request):
        return _error(401, 'UNAUTHORIZED')
    body = await _json_body(request)
    errors = be_contract.validate('personaGenerationJobRequest', body) if isinstance(body, dict) else ['<root>: not an object']
    if errors:
        return _error(422, 'INVALID_REQUEST', errors)
    job_id, attempt_no, digest = str(body['jobId']), int(body['attemptNo']), _sha(body)
    try:
        existing = _persona_row(job_id, attempt_no)
        if existing:
            if existing['body_sha256'] != digest:
                return _error(409, 'JOB_ID_CONFLICT')
            return JSONResponse({'jobId': job_id, 'attemptNo': attempt_no, 'status': existing['status']}, 202)
        if attempt_no < _latest_attempt(job_id):        # an older attempt arriving late: never re-run it
            return _error(409, 'JOB_ID_CONFLICT')
        row = {'job_id': job_id, 'attempt_no': attempt_no, 'body_sha256': digest,
               'body_json': json.dumps(body, ensure_ascii=False), 'status': 'QUEUED', 'error_code': None,
               'result_json': None, 'callback_status': None, 'seq': now_seq(), 'created_at': _now(), 'updated_at': _now()}
        if not PERSONA_JOBS.insert(_persona_key(job_id, attempt_no), row):   # 같은 시도가 동시에 두 번 오면 먼저 넣은 쪽
            existing = _persona_row(job_id, attempt_no)
            if existing and existing['body_sha256'] != digest:
                return _error(409, 'JOB_ID_CONFLICT')
            return JSONResponse({'jobId': job_id, 'attemptNo': attempt_no, 'status': existing['status']}, 202)
    except Exception:
        logger.exception('persona job store unavailable')
        return _error(503, 'UNAVAILABLE')
    _submit(run_persona_job, job_id, attempt_no)
    return JSONResponse({'jobId': job_id, 'attemptNo': attempt_no, 'status': 'QUEUED'}, 202)


@router.get('/internal/persona-generation-jobs/{job_id}')
async def persona_job_status(job_id: str, request: Request, attemptNo: int | None = None):  # noqa: N803 (BE name)
    if not _authorized(request):
        return _error(401, 'UNAUTHORIZED')
    row = _persona_row(job_id, attemptNo)
    if not row:
        return _error(404, 'JOB_NOT_FOUND')
    return JSONResponse(persona_status_body(row), 200)


def _failed(attempt_no: int, code: str) -> dict:
    return {'attemptNo': attempt_no, 'status': 'FAILED', 'basePromptVersion': None, 'errorCode': code,
            'personas': None}


def recover_persona_jobs() -> None:
    # 실행 중에 끊긴 작업은 GET 에 실패를 반환한다. 아직 시작 전인 작업은 다시 큐에 넣는다.
    for row in PERSONA_JOBS.list(tag='RUNNING'):
        failed = {'attemptNo': row['attempt_no'], 'status': 'FAILED', 'errorCode': 'AI_JOB_INTERRUPTED',
                  'personas': None, 'basePromptVersion': None}
        PERSONA_JOBS.set(_persona_key(row['job_id'], row['attempt_no']), when=lambda r: r['status'] == 'RUNNING',
                         status='FAILED', error_code='AI_JOB_INTERRUPTED', updated_at=_now(),
                         result_json=json.dumps(failed, ensure_ascii=False))
    for row in sorted(PERSONA_JOBS.list(tag='QUEUED'), key=lambda r: r.get('seq') or 0):
        _submit(run_persona_job, row['job_id'], row['attempt_no'])


def persona_profiles(persona_ids) -> dict[str, dict]:
    """BE personaId → {gender, position, affinity, avatarId?, ageGroup?, voicePackId?} (가장 최근 위원 작업 본문).
    목소리 배정(voice_casting)이 쓴다. 아바타 나이대·보이스팩은 BE 가 보내기 시작하면 함께 들어온다."""
    wanted = {str(pid) for pid in persona_ids or []}
    found: dict[str, dict] = {}
    if not wanted:
        return found
    for row in sorted(PERSONA_JOBS.list(), key=lambda r: r.get('seq') or 0, reverse=True):
        try:
            personas = json.loads(row['body_json']).get('personas') or []
        except (TypeError, ValueError, AttributeError):
            continue
        for persona in personas:
            pid = str(persona.get('personaId'))
            if pid in wanted and pid not in found:
                found[pid] = {key: persona.get(key) for key in
                              ('gender', 'position', 'affinity', 'avatarId', 'ageGroup', 'voicePackId')
                              if persona.get(key) not in (None, '')}
        if len(found) == len(wanted):
            break
    return found


def persona_affinities(persona_ids) -> dict[str, str]:
    """BE personaId → 우호도 코드(FRIENDLY · NEUTRAL · CHALLENGING).

    BE 는 질문을 새로 만들 위원(최초 5명, 설정에서 바꾼 위원)마다 페르소나 작업 본문에 affinity 코드를 넣어 보낸다
    (PersonaDispatchRepository). 회차를 시작할 때 그 값을 모아 회차 설정(personas.attitude)에 넣는다.
    같은 위원이 여러 작업에 있으면 가장 최근 작업의 값을 쓴다."""
    wanted = {str(pid) for pid in persona_ids or []}
    found: dict[str, str] = {}
    if not wanted:
        return found
    rows = sorted(PERSONA_JOBS.list(), key=lambda r: r.get('seq') or 0, reverse=True)
    for row in rows:
        try:
            personas = json.loads(row['body_json']).get('personas') or []
        except (TypeError, ValueError, AttributeError):
            continue
        for persona in personas:
            pid = str(persona.get('personaId'))
            if pid in wanted and pid not in found and persona.get('affinity') in ATTITUDES:
                found[pid] = persona['affinity']
        if len(found) == len(wanted):
            break
    return found



def run_persona_job(job_id: str, attempt_no: int) -> dict:
    """Runner: build → validate → store → (unless superseded) callback. Returns the stored result body."""
    # 재기동으로 큐에 다시 넣은 작업도 한 번만 실행한다.
    claimed = PERSONA_JOBS.set(_persona_key(job_id, attempt_no), when=lambda r: r['status'] == 'QUEUED',
                               status='RUNNING', updated_at=_now())
    row = _persona_row(job_id, attempt_no)
    if not claimed:
        return json.loads(row['result_json']) if row and row.get('result_json') else {}
    request = json.loads(row['body_json'])
    try:
        result = build_persona_result(request)
    except JobFailed as exc:
        logger.warning('persona job %s/%s failed: %s', job_id, attempt_no, exc)
        result = _failed(attempt_no, exc.code)
    except Exception:
        logger.exception('persona job %s/%s crashed', job_id, attempt_no)
        result = _failed(attempt_no, 'INTERNAL_ERROR')
    stored = _set_persona(job_id, attempt_no, status=result['status'], error_code=result.get('errorCode'),
                          result_json=json.dumps(result, ensure_ascii=False))
    if stored and result['status'] == 'SUCCEEDED':
        prep_progress.publish(f'question:{job_id}:{attempt_no}', 99)
    if _latest_attempt(job_id) > attempt_no:
        logger.info('persona job %s attempt %s superseded; result kept, no callback', job_id, attempt_no)
        _set_persona(job_id, attempt_no, callback_status='SUPERSEDED')
        return result
    status = post_to_be(f'/internal/persona-generation-jobs/{job_id}/result', result)
    _set_persona(job_id, attempt_no, callback_status=str(status) if status is not None else 'SKIPPED')
    return result


def _ready_analysis(project_id: str) -> dict:
    proposal = lab_store.get_proposal(project_id, None)
    if not proposal or proposal.get('status') != 'READY' or not proposal.get('analysis_json'):
        raise JobFailed('ANALYSIS_NOT_READY', f'PoC project {project_id} not READY')
    analysis = json.loads(proposal['analysis_json'])
    if analysis.get('pipeline') != 'agents':
        raise JobFailed('ANALYSIS_NOT_READY', 'analysis was not built by the agent pipeline')
    return analysis


def _norm(text: str) -> str:
    return re.sub(r'\W+', '', text or '').casefold()


def persona_prompt(judge: dict, persona: dict) -> str:
    """BE personas.prompt: the composer's customised judge (focus · specialty · persona_prompt · items)."""
    parts = [f"당신은 {persona.get('name') or judge.get('name')} 심사위원이다. 분야: {judge.get('name') or judge['key']}."]
    if judge.get('focus'):
        parts.append(f"중점 관점: {judge['focus']}.")
    if persona.get('specialty') or judge.get('specialty'):
        parts.append(f"세부 전문: {persona.get('specialty') or judge.get('specialty')}.")
    if judge.get('persona_prompt'):
        parts.append(str(judge['persona_prompt']).strip())
    if judge.get('item_keys'):
        parts.append(f"담당 평가항목: {', '.join(judge['item_keys'])}.")
    if judge.get('focus_topics'):
        parts.append(f"이번 사업에서 특히 볼 것: {', '.join(judge['focus_topics'][:6])}.")
    parts.append('근거 문서에 있는 내용으로만 묻고, 수치·근거·위치를 확인한다.')
    return ' '.join(parts)


def _voice(gender: str | None, index: int) -> str:
    choices = VOICES.get(str(gender or '').upper(), VOICES['MALE'])
    return choices[index % len(choices)]


def _persona_id(raw):
    text = str(raw)
    return int(text) if text.isdigit() else text


def _boundary_item(item: dict) -> dict:
    """alignment stores gap.severity as an int (1–3); contract questionGap.severity is string|null."""
    gap = item.get('gap')
    if gap and gap.get('severity') is not None and not isinstance(gap['severity'], str):
        return {**item, 'gap': {**gap, 'severity': str(gap['severity'])}}
    return item


def _resolve_be_evidence(request: dict, refs: list[dict], runs_by_type: dict,
                         matches: dict, client: httpx.Client, original_ids: dict | None = None) -> list[dict]:
    groups: list[list[dict]] = []
    for ref in refs[:3]:
        file_type = be_contract.FILE_TYPE.get(str(ref.get('source_type') or '').upper())
        quote = str(ref.get('quote') or '').strip()
        if be_evidence.is_native(ref):
            groups.append([ref])
            continue
        original_id = (original_ids or {}).get(ref.get('file_id'))
        # 여러 RFP를 합친 PoC 파일의 ID로는 BE 원본 하나를 특정할 수 없다.
        files = tuple(dict.fromkeys(str(f['fileId']) for f in request['files'] if f['fileType'] == file_type))
        if not quote or not files:
            return []
        key = (file_type, quote, original_id) if original_id else (file_type, quote)
        if file_type not in runs_by_type:
            try:
                chunks = be_chunk_search.citation_chunks(
                    request['projectId'], request['jobId'], request['attemptNo'], files, client=client)
                runs_by_type[file_type] = be_chunk_search.citation_runs([
                    chunk for chunk in chunks if str(chunk['fileId']) in files and chunk['fileType'] == file_type])
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                raise JobFailed('QUESTION_GENERATION_FAILED', f'BE evidence search: {type(exc).__name__}') from exc
        if key not in matches:
            runs = runs_by_type[file_type]
            if original_id:
                runs = [run for run in runs if run[0] == original_id]
            matches[key] = be_chunk_search.find_cited_sources(runs, quote, file_type)
        if not matches[key]:
            return []
        groups.append(matches[key])

    verified: list[dict] = []
    for group in groups:
        for source in group:
            if source not in verified:
                verified.append(source)
    if len(verified) <= 3:
        return verified
    # 한 인용구가 여러 문서 요소에 걸쳐 3개를 초과하면 인용별 대표 출처를 균형 있게 최대 3개까지 보존한다.
    capped: list[dict] = []
    max_depth = max((len(group) for group in groups), default=0)
    for depth in range(max_depth):
        for group in groups:
            if depth < len(group) and group[depth] not in capped:
                capped.append(group[depth])
                if len(capped) == 3:
                    return capped
    return capped


# 지금 처리 중인 위원 작업 본문(BE 원문 검색 범위용). _generate_all 이 contextvars 를 복사해 스레드에도 전달된다.
_PERSONA_REQUEST: contextvars.ContextVar[dict | None] = contextvars.ContextVar('persona_request', default=None)


def _project_search(project_id: str, analysis: dict):
    """(query, source_type, limit) → 근거 메타데이터.

    스위치(PTSSAM_BE_CHUNK_SEARCH_ENABLED)가 켜져 있으면 이 위원 작업 범위로 BE 원문 청크를 검색한다(be_evidence).
    그 근거는 BE 파일 위치를 그대로 가져서 결과를 보낼 때 다시 찾지 않는다. 아니면 분석 때 만든 문서 벡터."""
    from . import be_evidence, proposals         # 분석과 같은 임베딩 공급자(모델·차원이 같아야 함)
    from .mariadb_vector_store import open_document_store
    state: dict = {}

    def local(query: str, source_type: str, limit: int) -> list[dict]:
        if 'store' not in state:
            provider = proposals.configured_embedding_provider()
            state['provider'] = provider
            state['store'] = open_document_store(analysis.get('doc_namespace'), model_id=provider.model_id,
                                                 dimensions=provider.dimensions)
        vector = state['provider'].embed([query[:2000]])[0].vector
        return [dict(m['metadata']) for m in state['store'].query(vector=vector, filters={'source_type': source_type}
                                                                   if source_type else {}, limit=limit)
                if isinstance(m.get('metadata'), dict)]

    request = _PERSONA_REQUEST.get()
    scope = be_evidence.scope_from_request(request, attempt_no=int(request['attemptNo'])) \
        if request and be_evidence.enabled() else None
    return be_evidence.make_search(scope, fallback=local) if scope else local


def _custom_judge(judge: dict, persona: dict) -> dict:
    """변경된 위원 설정(세부 분야·직책·이름)을 기본 위원에 덮어쓴 판. 위원 에이전트 입력으로 쓴다."""
    specialty = str(persona.get('specialty') or '').strip()
    custom = dict(judge)
    custom['specialty'] = specialty or judge.get('specialty') or ''
    if specialty:
        topics = [item.strip() for item in specialty.split(',') if item.strip()]
        custom['focus'] = f"{specialty} — {judge.get('focus') or ''}".strip(' —')
        custom['focus_topics'] = [*topics, *[t for t in judge.get('focus_topics') or [] if t not in topics]][:6]
    extra = [f"이 위원({persona.get('name') or ''}, {persona.get('position') or ''})은 같은 분야의 다른 위원과 달리"
             f" 세부 분야 '{custom['specialty']}' 관점에서만 묻는다. 다른 세부 분야 질문을 되풀이하지 않는다."]
    custom['persona_prompt'] = ' '.join(x for x in (str(judge.get('persona_prompt') or '').strip(), *extra) if x)
    return custom


def _specialty_tokens(raw: str | None) -> frozenset[str]:
    return frozenset(_norm(part) for part in str(raw or '').split(',') if _norm(part))


def _needs_own_questions(judge: dict, persona: dict, pid, pool: list[dict],
                         initial_specialties: frozenset[str] | None = None) -> bool:
    """기본 질문 풀을 그대로 줄 수 있는가?
    - 초기 초안의 세부분야 집합과 동일하면 1단계 기본 질문 풀을 재사용한다(불필요한 5인 2중 생성 방지).
    - 사용자가 세부분야를 변경했거나, 풀 질문이 이미 다른 위원에게 발급됐으면 새로 만든다."""
    specialty = _norm(persona.get('specialty') or '')
    if specialty and specialty != _norm(judge.get('specialty') or ''):
        tokens = _specialty_tokens(persona.get('specialty'))
        expected = frozenset(_norm(t) for t in (initial_specialties or ()) if _norm(t))
        if not (expected and tokens == expected):
            return True
    for item in pool:
        linked = be_registry.question_for(be_contract.question_ref(item))
        if linked and linked.get('be_persona_id') not in (None, str(pid)):
            return True
    return False


def _generate_for_persona(project_id: str, analysis: dict, judge: dict, persona: dict, pid, job_id: str,
                          attempt_no: int, pool: list[dict], progress) -> list[dict]:
    """위원 설정을 반영한 새 질문(위원 에이전트 1회). 같은 작업으로 이미 만든 게 있으면 그대로 쓴다(재실행·재전송)."""
    saved = be_registry.persona_questions(job_id, pid, attempt_no)
    if saved:
        return saved
    from . import agents
    from .interfaces import open_doc_store
    from .proposals import configured_gateway
    custom = _custom_judge(judge, persona)
    try:
        summaries = open_doc_store().get_summaries(project_id)
    except Exception:
        summaries = {}
    avoid = [{'question': item.get('question_text', ''), 'answer': ''} for item in pool][:20]
    field_questions = field_data.references(job_id, attempt_no, persona, custom)
    if field_questions:
        logger.info('persona %s: %s field questions (%s selected)', pid, len(field_questions),
                    sum(1 for item in field_questions if item['origin'] == 'SELECTED'))
    try:
        generated, _ = agents.run_judge_agent(
            configured_gateway(), judge=custom, items=analysis.get('evaluation_items') or [],
            crosswalk=analysis.get('crosswalk') or [], summaries=summaries, search=_project_search(project_id, analysis),
            presenter_qas=avoid, field_questions=field_questions, flow=f'persona:{project_id}', progress=progress)
    except Exception as exc:
        raise JobFailed('QUESTION_GENERATION_FAILED', f'persona {pid}: {type(exc).__name__}: {exc}') from exc
    known = {_norm(item.get('question_text', '')) for item in pool}
    out = []
    for item in generated:
        key = _norm(item.get('question_text', ''))
        if not key or key in known:            # 기본 위원 질문과 같은 문장은 버린다
            continue
        known.add(key)
        out.append({**item, 'id': str(uuid.uuid4()), 'origin': 'PERSONA', 'be_persona_id': str(pid),
                    'category': {**(item.get('category') or {}), 'name': persona.get('name') or ''}})
    if not out:
        raise JobFailed('QUESTION_GENERATION_FAILED', f'persona {pid}: no new questions beyond the base pool')
    be_registry.save_persona_questions(project_id, pid, job_id, attempt_no, out)
    return out


def persona_concurrency() -> int:
    """PTSSAM_PERSONA_CONCURRENCY (기본 5): 위원 질문을 동시에 만드는 위원 수. 1이면 예전처럼 한 명씩."""
    try:
        value = int(os.environ.get('PTSSAM_PERSONA_CONCURRENCY', '').strip() or 5)
    except ValueError:
        return 5
    return max(1, min(value, 10))


def _persona_plan(persona: dict, judges: dict, analysis: dict, job_id: str, attempt_no: int,
                  initial_specialties: dict[str, frozenset[str]] | None = None) -> tuple:
    """(persona, judge, personaId, 기본 질문 풀, 새로 만들어야 하는가). LLM 호출 없이 정한다."""
    field = persona['field']
    judge = judges.get(FIELD_ROLE.get(field, ''))
    if not judge:
        raise JobFailed('PERSONA_LLM_FAILED', f'no judge for field {field}')
    key = judge['key']
    pid = _persona_id(persona['personaId'])
    seen: set[str] = set()
    pool = []
    for item in analysis.get('questions') or []:
        asker = item.get('asker') or (item.get('category') or {}).get('key')
        text_key = _norm(item.get('question_text', ''))
        if asker != key or not item.get('evidence_refs') or not text_key or text_key in seen:
            continue
        seen.add(text_key)
        pool.append(item)
    if not pool:
        raise JobFailed('QUESTION_GENERATION_FAILED', f'judge {key} has no questions with evidence')
    # 현장 자료를 연결한 위원은 그 자료를 반영한 질문을 새로 만든다(BE 는 fieldDataId 가 같은 결과만 받는다).
    expected_initial = (initial_specialties or {}).get(field)
    own = (_needs_own_questions(judge, persona, pid, pool, expected_initial)
           or bool(be_registry.persona_questions(job_id, pid, attempt_no))
           or bool(field_data.field_data_id(persona)))
    return persona, judge, pid, pool, own


def _generate_all(project_id: str, analysis: dict, job_id: str, attempt_no: int,
                  plans: list[tuple], progress: prep_progress.QuestionProgress) -> dict[int, list[dict]]:
    """새 질문이 필요한 위원마다 위원 에이전트를 동시에 돌린다(예전에는 위원 5명 × 1.5~2분을 한 명씩 돌렸다).

    결과는 위원 순서(index)로 돌려준다. 실패가 있으면 앞 순서 위원의 오류를 올린다. 먼저 끝난 위원의 질문은
    be_registry 에 저장돼 있어 재시도 때 다시 만들지 않는다."""
    targets = [(index, plan) for index, plan in enumerate(plans) if plan[4]]
    if not targets:
        return {}

    def one(index: int, plan: tuple) -> list[dict]:
        persona, judge, pid, pool, _ = plan
        report = partial(progress.update, index)
        questions = _generate_for_persona(project_id, analysis, judge, persona, pid, job_id, attempt_no, pool, report)
        report(80)
        return questions

    workers = min(len(targets), persona_concurrency())
    if workers == 1:
        return {index: one(index, plan) for index, plan in targets}
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f'persona-{job_id[:8]}') as executor:
        futures = [(index, executor.submit(contextvars.copy_context().run, one, index, plan)) for index, plan in targets]
        return {index: future.result() for index, future in futures}


def _free_ref(ref: str, pid, used: set[str]) -> str:
    """다른 위원이 이미 가진 참조·이번 응답에서 쓴 참조와 겹치지 않는 questionRef."""
    candidate, n = ref, 0
    while True:
        linked = be_registry.question_for(candidate)
        if candidate not in used and (not linked or linked.get('be_persona_id') in (None, str(pid))):
            return candidate
        n += 1
        candidate = str(uuid.uuid5(uuid.NAMESPACE_URL, f'ptssam:persona:{pid}:{ref}:{n}'))


def build_persona_result(request: dict) -> dict:
    if not flag_on('PTSSAM_BE_CHUNK_SEARCH_ENABLED'):
        return _build_persona_result(request)
    if not objects_enabled():
        raise JobFailed('QUESTION_VALIDATION_FAILED', 'BE evidence requires question objects')
    # 한 시도에서 반복하는 BE 검색은 같은 HTTP 연결을 재사용한다.
    token = _PERSONA_REQUEST.set(request)
    try:
        with httpx.Client(trust_env=False) as client:
            return _build_persona_result(request, client)
    finally:
        _PERSONA_REQUEST.reset(token)


def _build_persona_result(request: dict, search_client: httpx.Client | None = None) -> dict:
    """기본 또는 커스텀 질문을 준비하고 BE 콜백에 보낼 근거를 확정한다."""
    attempt_no = int(request['attemptNo'])
    job_id = str(request['jobId'])
    linked = be_registry.project_for(str(request['projectId']))
    if not linked:
        raise JobFailed('ANALYSIS_NOT_READY', f"BE project {request['projectId']} not linked")
    project_id, file_map = linked
    analysis = _ready_analysis(project_id)
    judges = {judge.get('base_role'): judge for judge in analysis.get('judges') or []}
    poc_to_be = {poc: be for be, poc in file_map.items()}
    files = lab_store.list_project_files(project_id)
    labels = {row['id']: row['filename'] for row in files}
    original_ids = {row['id']: row['be_file_id'] for row in files if row.get('be_file_id')}
    runs_by_type, evidence_cache = {}, {}
    used_refs: set[str] = set()
    members, links, persona_links = [], [], []
    targets = [p for p in request['personas'] if p.get('regenerate', True) is not False]
    if not targets:
        raise JobFailed('QUESTION_VALIDATION_FAILED', 'no persona to generate')
    from . import be_initial_drafts
    initial_specs = be_initial_drafts.initial_specialty_names(str(request['projectId']))
    plans = [_persona_plan(persona, judges, analysis, job_id, attempt_no, initial_specs) for persona in targets]
    progress = prep_progress.QuestionProgress(job_id, attempt_no, len(plans))
    for index, plan in enumerate(plans):
        if not plan[4]:
            progress.update(index, 80)
    generated = _generate_all(project_id, analysis, job_id, attempt_no, plans, progress)
    for index, (persona, judge, pid, pool, own) in enumerate(plans):
        field = persona['field']
        role = FIELD_ROLE.get(field, '')
        key = judge['key']
        source = generated[index] if own else pool
        questions = []
        for completed, item in enumerate(source, 1):
            # 기본·커스텀 모두 실제 반환할 질문의 인용을 원본 파일에서 확인한다.
            if search_client is not None:
                native = [ref for ref in item.get('evidence_refs') or [] if be_evidence.is_native(ref)][:3]
                if native and len(native) == len((item.get('evidence_refs') or [])[:3]):
                    refs = native            # BE 원문에서 가져온 근거: 위치가 이미 BE 기준이라 다시 찾지 않는다
                else:
                    refs = _resolve_be_evidence(request, item['evidence_refs'], runs_by_type, evidence_cache,
                                                search_client, original_ids)
                if not refs:
                    progress.update(index, 80 + 15 * completed // len(source))
                    continue
                question = be_contract.generated_question(_boundary_item({**item, 'evidence_refs': refs}), field)
            else:
                question = be_contract.generated_question(_boundary_item(item), field, labels, poc_to_be)
            question['questionRef'] = _free_ref(question['questionRef'], pid, used_refs)
            used_refs.add(question['questionRef'])
            questions.append(question)
            links.append((question['questionRef'], item['id'], str(pid)))
            progress.update(index, 80 + 15 * completed // len(source))
        if not questions:
            raise JobFailed('QUESTION_GENERATION_FAILED', f'judge {key} has no questions with evidence')
        voice = _voice(persona.get('gender'), index)
        attitude = persona.get('affinity') if persona.get('affinity') in ATTITUDES else 'NEUTRAL'
        members.append({
            'personaId': pid, 'prompt': persona_prompt(_custom_judge(judge, persona) if own else judge, persona),
            'attributes': {'fieldCode': field, 'legacyRole': role, 'judgeKey': key,
                           'focus': str((_custom_judge(judge, persona) if own else judge).get('focus') or ''),
                           'specialty': persona.get('specialty') or judge.get('specialty'),
                           'itemKeys': list(judge.get('item_keys') or []),
                           'crosswalkIds': list(judge.get('crosswalk_ids') or []),
                           'focusTopics': list(judge.get('focus_topics') or []), 'voice': voice,
                           'questionAttitude': attitude},
            'questions': questions})
        if field_data.field_data_id(persona):
            members[-1]['fieldDataId'] = field_data.field_data_id(persona)   # 요청 값 그대로(BE 가 대조한다)
        persona_links.append((pid, key, field, voice))
    result = {'attemptNo': attempt_no, 'status': 'SUCCEEDED', 'basePromptVersion': be_contract.BASE_PROMPT_VERSION,
              'errorCode': None, 'personas': members}
    # 조직 BE(develop 44bcbb9, PR #42) GeneratedQuestion = {text, priority(int), ...나머지는 questions.metadata JSONB}.
    # 질문 객체가 기본. 새 콜백 형식이 배포되지 않은 BE면 PTSSAM_BE_QUESTIONS_AS_OBJECTS=off 로 문자열을 보낸다.
    errors = be_contract.validate('personaGenerationJobResult', result)
    if errors:
        raise JobFailed('QUESTION_VALIDATION_FAILED', '; '.join(errors[:5]))
    if objects_enabled():
        result = slim_for_be(result)
    else:
        result = _strings_fallback(result)
    if not be_registry.link_persona_result(job_id, attempt_no, project_id, persona_links, links):
        raise JobFailed('PERSONA_JOB_SUPERSEDED', f'persona job {job_id}/{attempt_no} superseded')
    return result


_DROP_EMPTY_REF_KEYS = ('page', 'logicalPage', 'bbox', 'charStart', 'charEnd', 'section')


def callback_limit() -> int:
    """BE WebFlux 기본 수신 한도 256KB(spring.codec.max-in-memory-size) 아래로 맞춘다."""
    return int(os.environ.get('PTSSAM_BE_MAX_CALLBACK_BYTES', '250000') or 250000)


def _size(body: dict) -> int:
    return len(json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


def slim_for_be(result: dict) -> dict:
    """BE GeneratedQuestion {text, priority, ...metadata} 전송용으로 줄인다(11/23 실측: 질문 61개 279KB → 172KB).
    - evidence(최상위)는 meta.evidenceRefs와 같은 내용이라 뺀다. expertFieldCodes도 personas.field와 같아 뺀다.
    - 근거 좌표의 null 필드를 뺀다.
    - 그래도 callback_limit()을 넘으면 질문이 가장 많은 위원부터 우선순위가 낮은(숫자가 큰) 질문을 덜어낸다(위원당 최소 5개).
    덜어낸 질문은 AI 질문 풀에는 그대로 남는다(BE 화면·세션 후보에서만 빠짐)."""
    for member in result.get('personas') or []:
        for question in member['questions']:
            question.pop('evidence', None)
            question.pop('expertFieldCodes', None)
            for ref in (question.get('meta') or {}).get('evidenceRefs') or []:
                for key in _DROP_EMPTY_REF_KEYS:
                    if ref.get(key) is None:
                        ref.pop(key, None)
    limit, dropped = callback_limit(), 0
    while _size(result) > limit:
        member = max(result['personas'], key=lambda m: len(m['questions']))
        if len(member['questions']) <= 5:
            logger.warning('persona callback still %s bytes > %s with 5 questions each', _size(result), limit)
            break
        worst = max(range(len(member['questions'])), key=lambda i: (member['questions'][i].get('priority') or 3, i))
        member['questions'].pop(worst)
        dropped += 1
    if dropped:
        logger.warning('persona callback trimmed %s low-priority questions to fit %s bytes', dropped, limit)
    return result


def _strings_fallback(result: dict) -> dict:
    """02 5.4 폴백: 문자열 질문만 보내고 객체는 question_meta 기록에 (personaId, sha256(text))로 보관."""
    for member in result['personas']:
        texts = []
        for question in member['questions']:
            text = question['text']
            texts.append(text)
            persona_id, digest = str(member['personaId']), hashlib.sha256(text.encode('utf-8')).hexdigest()
            QUESTION_META.put(key(persona_id, digest), {'persona_id': persona_id, 'text_sha256': digest,
                                                        'question_ref': question['questionRef'], 'question': question,
                                                        'created_at': _now()})
        member['questions'] = texts
    return result


def question_meta_fallback(persona_id, text: str) -> dict | None:
    row = QUESTION_META.get(key(str(persona_id), hashlib.sha256(text.encode('utf-8')).hexdigest()))
    return row['question'] if row else None


# ---------------------------------------------------------------- document-jobs = 프로젝트 분석 (02 2.5 · 2.6)

def _file_set_errors(body: Any) -> list[str]:
    if not isinstance(body, dict):
        return ['<root>: not an object']
    errors = [f'{key}: required string' for key in ('jobId', 'projectId')
              if not isinstance(body.get(key), str) or not body.get(key)]
    files = body.get('files')
    if not isinstance(files, list) or not files:
        return errors + ['files: required non-empty array']
    kinds = []
    for n, item in enumerate(files):
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item.get(k)
                                                 for k in ('fileId', 'fileType', 'storageKey')):
            errors.append(f'files/{n}: fileId, fileType, storageKey required')
            continue
        if item['fileType'] not in ('RFP', 'PROPOSAL', 'EXPECTED_QA', 'ADDITIONAL'):
            errors.append(f"files/{n}/fileType: {item['fileType']!r}")
        kinds.append(item['fileType'])
    if kinds.count('RFP') < 1:
        errors.append('files: RFP ≥ 1')
    if not 1 <= kinds.count('PROPOSAL') <= 5:
        errors.append('files: 1 ≤ PROPOSAL ≤ 5')
    if kinds.count('EXPECTED_QA') > 1:
        errors.append('files: EXPECTED_QA ≤ 1')
    if body.get('pocProjectId') is not None and not isinstance(body.get('pocProjectId'), str):
        errors.append('pocProjectId: string')
    return errors


def _document_row(job_id: str) -> dict | None:
    return DOCUMENT_JOBS.get(key(job_id))


def _set_document(job_id: str, **fields) -> None:
    DOCUMENT_JOBS.set(key(job_id), updated_at=_now(), **fields)


@router.post('/internal/document-jobs')
async def accept_document_job(request: Request):
    if not _authorized(request):
        return _error(401, 'UNAUTHORIZED')
    body = await _json_body(request)
    errors = _file_set_errors(body)
    if errors:
        return _error(422, 'INVALID_FILE_SET', errors)
    job_id, digest = body['jobId'], _sha(body)
    try:
        existing = _document_row(job_id)
        if existing:
            if existing['body_sha256'] != digest:
                return _error(409, 'JOB_ID_CONFLICT')
            return JSONResponse({'jobId': job_id, 'projectId': body['projectId'], 'status': existing['status']}, 202)
        row = {'job_id': job_id, 'project_id': str(body['projectId']), 'body_sha256': digest,
               'body_json': json.dumps(body, ensure_ascii=False), 'status': 'QUEUED', 'error_code': None,
               'poc_project_id': None, 'persona_set_id': None, 'callback_status': None, 'seq': now_seq(),
               'created_at': _now(), 'updated_at': _now()}
        if not DOCUMENT_JOBS.insert(key(job_id), row):
            existing = _document_row(job_id)
            if existing and existing['body_sha256'] != digest:
                return _error(409, 'JOB_ID_CONFLICT')
            return JSONResponse({'jobId': job_id, 'projectId': body['projectId'], 'status': existing['status']}, 202)
    except Exception:
        logger.exception('document job store unavailable')
        return _error(503, 'UNAVAILABLE')
    _submit(run_document_job, job_id)
    return JSONResponse({'jobId': job_id, 'projectId': body['projectId'], 'status': 'QUEUED'}, 202)


@router.get('/internal/document-jobs/{job_id}')
async def document_job_status(job_id: str, request: Request):
    if not _authorized(request):
        return _error(401, 'UNAUTHORIZED')
    row = _document_row(job_id)
    if not row:
        return _error(404, 'JOB_NOT_FOUND')
    return JSONResponse({'jobId': job_id, 'status': row['status'], 'errorCode': row['error_code']}, 200)


_POC_KIND = {'RFP': 'RFP', 'PROPOSAL': 'PROPOSAL', 'EXPECTED_QA': 'EXPECTED_QA', 'ADDITIONAL': 'PRESENTATION'}


def build_file_map(be_files: list[dict], poc_files: list[dict]) -> dict[str, str]:
    """BE fileId → PoC file id, matched by kind in upload order (02 8.6: ADDITIONAL = PoC PRESENTATION)."""
    pools: dict[str, list[str]] = {}
    submitted = {(_POC_KIND.get(item['fileType'], item['fileType']), str(item['fileId'])) for item in be_files}
    mapping = {}
    for row in poc_files:
        if row.get('be_file_id'):
            file_id = row['be_file_id']
            if (row['kind'], file_id) in submitted:
                mapping[file_id] = row['id']
            continue
        pools.setdefault(row['kind'], []).append(row['id'])
    if sum(item['fileType'] == 'PROPOSAL' for item in be_files) > 1:
        # Positional fallback cannot establish which original document supplied the evidence.
        if len(mapping) != len(be_files) or len(set(mapping.values())) != len(be_files):
            raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', 'cannot identify every submitted source file')
        return mapping
    for item in be_files:
        if item['fileId'] in mapping:
            continue
        pool = pools.get(_POC_KIND.get(item['fileType'], item['fileType'])) or []
        if pool:
            mapping[item['fileId']] = pool.pop(0)
    return mapping


def _wait_ready(project_id: str, draft_job_id: str | None = None) -> dict:
    last_percent = -1
    deadline = time.monotonic() + float(os.environ.get('PTSSAM_BE_ANALYSIS_WAIT_SEC', '1200') or 1200)
    while True:
        proposal = lab_store.get_proposal(project_id, None)
        if not proposal:
            raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', f'PoC project {project_id} missing')
        if draft_job_id and proposal.get('status') in ('ANALYZING', 'READY'):
            value = proposal.get('progress')
            if type(value) is int:
                percent = min(99, max(0, value))
                if percent > last_percent:
                    prep_progress.publish(f'draft-raw:{draft_job_id}', percent)
                    last_percent = percent
        if proposal.get('status') == 'READY':
            return _ready_analysis(project_id)
        if proposal.get('status') != 'ANALYZING':
            if proposal.get('status') == 'FAILED' and proposal.get('error_code') == EXPECTED_QA_FORMAT_INVALID:
                raise JobFailed(EXPECTED_QA_FORMAT_INVALID)
            raise JobFailed('ANALYSIS_LLM_FAILED', f"PoC analysis status {proposal.get('status')}")
        if time.monotonic() >= deadline:
            raise JobFailed('ANALYSIS_TIMEOUT')
        _sleep(5)


def run_document_job(job_id: str) -> dict:
    row = _document_row(job_id)
    if not row or row['status'] not in ACTIVE:
        return {'status': row['status'] if row else 'FAILED', 'errorCode': row.get('error_code') if row else None}
    _set_document(job_id, status='RUNNING')
    body = json.loads(row['body_json'])
    try:
        linked = be_registry.project_for(body['projectId'])
        project_id = (linked[0] if linked else None) or body.get('pocProjectId')
        if not project_id:
            raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', f"BE project {body['projectId']} not linked to a PoC project")
        file_map = build_file_map(body['files'], lab_store.list_project_files(project_id))
        if any(item['fileType'] == 'PROPOSAL' and item['fileId'] not in file_map for item in body['files']):
            raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', 'submitted proposal is missing from the analyzed project')
        be_registry.link_project(body['projectId'], project_id, file_map)
        _wait_ready(project_id)
        # 조직 BE의 personas/initial은 마스터 테이블 id(PersonaDraft)를 받는다. 이 요청에는 선택지(id)가 없으므로
        # 초안은 보내지 않는다 — 새 BE 흐름에서는 initial-persona-draft-jobs(be_initial_drafts)가 초안을 만든다.
        result = {'status': 'SUCCEEDED', 'errorCode': None}
        _set_document(job_id, poc_project_id=project_id)
    except JobFailed as exc:
        logger.warning('document job %s failed: %s', job_id, exc)
        result = {'status': 'FAILED', 'errorCode': exc.code}
    except Exception:
        logger.exception('document job %s crashed', job_id)
        result = {'status': 'FAILED', 'errorCode': 'INTERNAL_ERROR'}
    _set_document(job_id, status=result['status'], error_code=result['errorCode'])
    status = post_to_be(f'/internal/document-jobs/{job_id}/result', result)   # only after drafts were 2xx (02 2.5)
    _set_document(job_id, callback_status=str(status) if status is not None else 'SKIPPED')
    return result
