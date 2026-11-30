"""BE 연동 1 (P-05): 프로젝트 분석 작업 + 페르소나 생성 작업 — BE 디스패처가 부르는 내부 API.

  POST /internal/document-jobs                       02 2.5 (프로젝트 분석) → 성공 콜백(옛 흐름, 초안은 보내지 않음)
  GET  /internal/document-jobs/{jobId}               02 2.5 GET 복구 {jobId, status, errorCode}
  POST /internal/persona-generation-jobs             02 5.2 (멱등 키 = (jobId, attemptNo))
  GET  /internal/persona-generation-jobs/{jobId}     02 5.3 GET 복구 (?attemptNo=n, 없으면 최신 시도)

콜백 본문은 contracts/be_ai_v1_1.json(계약 v1.2)으로 검증한 뒤 보낸다. 조직 develop BE의 콜백 DTO가
질문을 객체 `{text, priority, ...}`로 받는다(PR #42, 나머지 필드는 questions.metadata JSONB). **질문 객체가 기본**이고
(be_contract.generated_question = 02 5.4 + meta), 새 형식이 배포되지 않은 BE면 PTSSAM_BE_QUESTIONS_AS_OBJECTS=off 로
문자열만 보내고 객체는 로컬 `ai_question_meta`에 (personaId, sha256(text))로 둔다.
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

from . import be_chunk_search, be_contract, be_registry, lab_store
from .agent_loop import flag_on

logger = logging.getLogger('ptssam.be_jobs')
router = APIRouter()

FIELD_ROLE = {field: role for role, field in be_contract.ROLE_FIELD.items()}   # FINANCE→BIZ, TECHNOLOGY→TEC, …
# PoC panel order (agent_prompts.BASE_ROLES ↔ JUDGE_KEYS): J1 BIZ · J2 TEC · J3 OPS · J4 QSS · J5 PRF. The judge is found by
# its base_role, never by key (keys are positional; base_role is what the composer assigned).
VOICES = {'MALE': ('ash', 'cedar'), 'FEMALE': ('marin', 'coral', 'sage')}
ATTITUDES = ('FRIENDLY', 'NEUTRAL', 'CHALLENGING')
ACTIVE = ('QUEUED', 'RUNNING')

_SCHEMA = '''
CREATE TABLE IF NOT EXISTS ai_be_persona_jobs (
    job_id TEXT NOT NULL, attempt_no INTEGER NOT NULL, body_sha256 TEXT NOT NULL, body_json TEXT NOT NULL,
    status TEXT NOT NULL, error_code TEXT, result_json TEXT, callback_status TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (job_id, attempt_no)
);
CREATE TABLE IF NOT EXISTS ai_be_document_jobs (
    job_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, body_sha256 TEXT NOT NULL, body_json TEXT NOT NULL,
    status TEXT NOT NULL, error_code TEXT, poc_project_id TEXT, persona_set_id TEXT, callback_status TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_question_meta (
    persona_id TEXT NOT NULL, text_sha256 TEXT NOT NULL, question_ref TEXT NOT NULL UNIQUE,
    question_json TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (persona_id, text_sha256)
);
'''


class JobFailed(Exception):
    def __init__(self, code: str, detail: str = ''):
        super().__init__(f'{code}: {detail}' if detail else code)
        self.code = code


# ---------------------------------------------------------------- infra (patched in tests)

def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _db():
    db = lab_store._connect()
    db.executescript(_SCHEMA)
    return db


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

def _persona_row(job_id: str, attempt_no: int | None = None) -> dict | None:
    with _db() as db:
        if attempt_no is None:
            row = db.execute('SELECT * FROM ai_be_persona_jobs WHERE job_id=? ORDER BY attempt_no DESC LIMIT 1',
                             (job_id,)).fetchone()
        else:
            row = db.execute('SELECT * FROM ai_be_persona_jobs WHERE job_id=? AND attempt_no=?',
                             (job_id, attempt_no)).fetchone()
    return dict(row) if row else None


def _latest_attempt(job_id: str) -> int:
    with _db() as db:
        row = db.execute('SELECT MAX(attempt_no) AS n FROM ai_be_persona_jobs WHERE job_id=?', (job_id,)).fetchone()
    return int(row['n'] or 0)


def _set_persona(job_id: str, attempt_no: int, **fields) -> None:
    fields['updated_at'] = _now()
    assignments = ','.join(f'{k}=?' for k in fields)
    with _db() as db:
        db.execute(f'UPDATE ai_be_persona_jobs SET {assignments} WHERE job_id=? AND attempt_no=?',
                   (*fields.values(), job_id, attempt_no))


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
        with _db() as db:
            db.execute('INSERT INTO ai_be_persona_jobs (job_id, attempt_no, body_sha256, body_json, status, created_at, '
                       'updated_at) VALUES (?,?,?,?,?,?,?)',
                       (job_id, attempt_no, digest, json.dumps(body, ensure_ascii=False), 'QUEUED', _now(), _now()))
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
    # 운영 API는 SQLite 볼륨을 한 프로세스에서 사용한다. 실행 중 끊긴 작업은 GET에 실패를 반환한다.
    with _db() as db:
        db.execute("""
            UPDATE ai_be_persona_jobs SET status='FAILED', error_code='AI_JOB_INTERRUPTED', updated_at=?,
                result_json=json_object('attemptNo', attempt_no, 'status', 'FAILED', 'errorCode', 'AI_JOB_INTERRUPTED',
                                        'personas', NULL, 'basePromptVersion', NULL)
            WHERE status='RUNNING'
            """, (_now(),))
        queued = db.execute("""
            SELECT job_id, attempt_no FROM ai_be_persona_jobs WHERE status='QUEUED' ORDER BY created_at
            """).fetchall()
    for job in queued:
        _submit(run_persona_job, job['job_id'], job['attempt_no'])


def persona_affinities(persona_ids) -> dict[str, str]:
    """BE personaId → 우호도 코드(FRIENDLY · NEUTRAL · CHALLENGING).

    BE 는 질문을 새로 만들 위원(최초 5명, 설정에서 바꾼 위원)마다 페르소나 작업 본문에 affinity 코드를 넣어 보낸다
    (PersonaDispatchRepository). 회차를 시작할 때 그 값을 모아 회차 설정(personas.attitude)에 넣는다.
    같은 위원이 여러 작업에 있으면 가장 최근 작업의 값을 쓴다."""
    wanted = {str(pid) for pid in persona_ids or []}
    found: dict[str, str] = {}
    if not wanted:
        return found
    with _db() as db:
        rows = db.execute('SELECT body_json FROM ai_be_persona_jobs ORDER BY created_at DESC').fetchall()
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
    with _db() as db:
        claimed = db.execute("""
            UPDATE ai_be_persona_jobs SET status='RUNNING', updated_at=?
            WHERE job_id=? AND attempt_no=? AND status='QUEUED'
            """, (_now(), job_id, attempt_no)).rowcount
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
    _set_persona(job_id, attempt_no, status=result['status'], error_code=result.get('errorCode'),
                 result_json=json.dumps(result, ensure_ascii=False))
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


def _file_labels(project_id: str) -> dict[str, str]:
    try:
        return {row['id']: row['filename'] for row in lab_store.list_project_files(project_id)}
    except Exception:
        return {}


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
                         matches: dict, client: httpx.Client) -> list[dict]:
    verified = []
    for ref in refs[:3]:
        file_type = be_contract.FILE_TYPE.get(str(ref.get('source_type') or '').upper())
        quote = str(ref.get('quote') or '').strip()
        # 여러 RFP를 합친 PoC 파일의 ID로는 BE 원본 하나를 특정할 수 없다.
        files = tuple(dict.fromkeys(str(f['fileId']) for f in request['files'] if f['fileType'] == file_type))
        if not quote or not files:
            return []
        key = (file_type, quote)
        if file_type not in runs_by_type:
            try:
                chunks = be_chunk_search.citation_chunks(
                    request['projectId'], request['jobId'], request['attemptNo'], files, client=client)
                runs_by_type[file_type] = be_chunk_search.citation_runs([
                    chunk for chunk in chunks if str(chunk['fileId']) in files and chunk['fileType'] == file_type])
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                raise JobFailed('QUESTION_GENERATION_FAILED', f'BE evidence search: {type(exc).__name__}') from exc
        if key not in matches:
            matches[key] = be_chunk_search.find_cited_sources(runs_by_type[file_type], quote, file_type)
        if not matches[key]:
            return []
        for source in matches[key]:
            if source not in verified:
                verified.append(source)
    # 계약의 세 출처 한도를 넘어가면 일부 근거만 있는 질문을 저장하지 않는다.
    return verified if len(verified) <= 3 else []


def _project_search(project_id: str, analysis: dict):
    """(query, source_type, limit) → 근거 메타데이터. 분석 때 만든 문서 벡터(analysis.doc_namespace)를 그대로 쓴다."""
    from . import proposals                      # 분석과 같은 임베딩 공급자(모델·차원이 같아야 함)
    from .mariadb_vector_store import open_document_store
    provider = proposals.configured_embedding_provider()
    store = open_document_store(analysis.get('doc_namespace'), model_id=provider.model_id,
                                dimensions=provider.dimensions)

    def search(query: str, source_type: str, limit: int) -> list[dict]:
        vector = provider.embed([query[:2000]])[0].vector
        return [dict(m['metadata']) for m in store.query(vector=vector, filters={'source_type': source_type}
                                                          if source_type else {}, limit=limit)
                if isinstance(m.get('metadata'), dict)]
    return search


def _custom_judge(judge: dict, persona: dict) -> dict:
    """변경된 위원 설정(세부 분야·직책·이름)을 기본 위원에 덮어쓴 판. 위원 에이전트 입력으로 쓴다."""
    specialty = str(persona.get('specialty') or '').strip()
    custom = dict(judge)
    custom['specialty'] = specialty or judge.get('specialty') or ''
    if specialty:
        custom['focus'] = f"{specialty} — {judge.get('focus') or ''}".strip(' —')
        custom['focus_topics'] = [specialty, *[t for t in judge.get('focus_topics') or [] if t != specialty]][:6]
    extra = [f"이 위원({persona.get('name') or ''}, {persona.get('position') or ''})은 같은 분야의 다른 위원과 달리"
             f" 세부 분야 '{custom['specialty']}' 관점에서만 묻는다. 다른 세부 분야 질문을 되풀이하지 않는다."]
    custom['persona_prompt'] = ' '.join(x for x in (str(judge.get('persona_prompt') or '').strip(), *extra) if x)
    return custom


def _needs_own_questions(judge: dict, persona: dict, pid, pool: list[dict]) -> bool:
    """기본 질문 풀을 그대로 줄 수 있는가? 세부 분야가 바뀌었거나, 풀 질문이 이미 다른 위원에게 발급됐으면 새로 만든다."""
    specialty = _norm(persona.get('specialty') or '')
    if specialty and specialty != _norm(judge.get('specialty') or ''):
        return True
    for item in pool:
        linked = be_registry.question_for(be_contract.question_ref(item))
        if linked and linked.get('be_persona_id') not in (None, str(pid)):
            return True
    return False


def _generate_for_persona(project_id: str, analysis: dict, judge: dict, persona: dict, pid, job_id: str,
                          attempt_no: int, pool: list[dict]) -> list[dict]:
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
    try:
        generated, _ = agents.run_judge_agent(
            configured_gateway(), judge=custom, items=analysis.get('evaluation_items') or [],
            crosswalk=analysis.get('crosswalk') or [], summaries=summaries, search=_project_search(project_id, analysis),
            presenter_qas=avoid, flow=f'persona:{project_id}')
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
    with httpx.Client(trust_env=False) as client:
        return _build_persona_result(request, client)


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
    labels = _file_labels(project_id)
    runs_by_type, evidence_cache = {}, {}
    used_refs: set[str] = set()
    members, links, persona_links = [], [], []
    targets = [p for p in request['personas'] if p.get('regenerate', True) is not False]
    if not targets:
        raise JobFailed('QUESTION_VALIDATION_FAILED', 'no persona to generate')
    for index, persona in enumerate(targets):
        field = persona['field']
        role = FIELD_ROLE.get(field, '')
        judge = judges.get(role)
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
        own = _needs_own_questions(judge, persona, pid, pool) or bool(be_registry.persona_questions(job_id, pid, attempt_no))
        source = _generate_for_persona(project_id, analysis, judge, persona, pid, job_id, attempt_no, pool) if own else pool
        questions = []
        for item in source:
            # 기본·커스텀 모두 실제 반환할 질문의 인용을 원본 파일에서 확인한다.
            if search_client is not None:
                refs = _resolve_be_evidence(request, item['evidence_refs'], runs_by_type, evidence_cache, search_client)
                if not refs:
                    continue
                question = be_contract.generated_question(_boundary_item({**item, 'evidence_refs': refs}), field)
            else:
                question = be_contract.generated_question(_boundary_item(item), field, labels, poc_to_be)
            question['questionRef'] = _free_ref(question['questionRef'], pid, used_refs)
            used_refs.add(question['questionRef'])
            questions.append(question)
            links.append((question['questionRef'], item['id'], str(pid)))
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
    """02 5.4 폴백: 문자열 질문만 보내고 객체는 ai_question_meta에 (personaId, sha256(text))로 보관."""
    rows = []
    for member in result['personas']:
        texts = []
        for question in member['questions']:
            text = question['text']
            texts.append(text)
            rows.append((str(member['personaId']), hashlib.sha256(text.encode('utf-8')).hexdigest(),
                         question['questionRef'], json.dumps(question, ensure_ascii=False), _now()))
        member['questions'] = texts
    with _db() as db:
        db.executemany('INSERT OR REPLACE INTO ai_question_meta VALUES (?,?,?,?,?)', rows)
    return result


def question_meta_fallback(persona_id, text: str) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT question_json FROM ai_question_meta WHERE persona_id=? AND text_sha256=?',
                         (str(persona_id), hashlib.sha256(text.encode('utf-8')).hexdigest())).fetchone()
    return json.loads(row['question_json']) if row else None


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
    if kinds.count('PROPOSAL') != 1:
        errors.append('files: PROPOSAL = 1')
    if kinds.count('EXPECTED_QA') > 1:
        errors.append('files: EXPECTED_QA ≤ 1')
    if body.get('pocProjectId') is not None and not isinstance(body.get('pocProjectId'), str):
        errors.append('pocProjectId: string')
    return errors


def _document_row(job_id: str) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT * FROM ai_be_document_jobs WHERE job_id=?', (job_id,)).fetchone()
    return dict(row) if row else None


def _set_document(job_id: str, **fields) -> None:
    fields['updated_at'] = _now()
    assignments = ','.join(f'{k}=?' for k in fields)
    with _db() as db:
        db.execute(f'UPDATE ai_be_document_jobs SET {assignments} WHERE job_id=?', (*fields.values(), job_id))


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
        with _db() as db:
            db.execute('INSERT INTO ai_be_document_jobs (job_id, project_id, body_sha256, body_json, status, '
                       'created_at, updated_at) VALUES (?,?,?,?,?,?,?)',
                       (job_id, body['projectId'], digest, json.dumps(body, ensure_ascii=False), 'QUEUED',
                        _now(), _now()))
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
    for row in poc_files:
        pools.setdefault(row['kind'], []).append(row['id'])
    mapping = {}
    for item in be_files:
        pool = pools.get(_POC_KIND.get(item['fileType'], item['fileType'])) or []
        if pool:
            mapping[item['fileId']] = pool.pop(0)
    return mapping


def _wait_ready(project_id: str) -> dict:
    deadline = time.monotonic() + float(os.environ.get('PTSSAM_BE_ANALYSIS_WAIT_SEC', '1200') or 1200)
    while True:
        proposal = lab_store.get_proposal(project_id, None)
        if not proposal:
            raise JobFailed('PARSED_DOCUMENT_NOT_FOUND', f'PoC project {project_id} missing')
        if proposal.get('status') == 'READY':
            return _ready_analysis(project_id)
        if proposal.get('status') != 'ANALYZING':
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
