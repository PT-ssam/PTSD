"""P-07 BE 연동 2: 평가 작업 `/internal/evaluation-jobs` (02 7.2–7.4, 계약 v1.1 evaluationJob*).

  POST /internal/evaluation-jobs                       202 접수 / 같은 본문 202(재실행 없음) / 더 큰 attemptNo 202(새 시도)
                                                       / 같은 attemptNo 다른 본문·더 작은 attemptNo 409 / 형식 오류 422
                                                       / 작업 저장소 장애 503
  GET  /internal/evaluation-jobs/{jobId}?attemptNo=n   {jobId, attemptNo, status, startedAt, heartbeatAt, progress, errorCode, report?}

실행: BE sessionId → PoC 회차(be_registry.session_for) → 회차 보고서(기존 round_reports/round_graphs 그대로:
회차가 끝나지 않았으면 rounds.end_round, 보고서 작업이 끝날 때까지 상태를 읽음) → `ptssam.report/v1` 변환(D34 등급)
→ 계약 검증 → 콜백 `POST {PTSSAM_BE_BASE_URL}/api/internal/evaluation-jobs/{jobId}/result`.
실행 중에는 PTSSAM_EVAL_HEARTBEAT_SEC(기본 30초)마다 heartbeatAt 갱신. PTSSAM_EVAL_TIMEOUT_SEC(기본 1800) 넘으면 FAILED TIMEOUT.

11/27 폴백(02 7.4 끝): self_evaluate(be_session_id) — AI가 만든 jobId·attemptNo=1로 같은 경로를 돈다.
P-06 턴 로직이 session.ended 때 PTSSAM_EVAL_SELF_START=on이면 부른다(evaluation_jobs.self_start_enabled()).
"""
from __future__ import annotations

import asyncio

import hashlib
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from . import be_chunk_search, be_contract, be_registry, lab_store
from .agent_loop import flag_on
from .ai_records import RecordStoreUnavailable, Table, key

if TYPE_CHECKING:
    from .round_reports import ClaimRetriever

logger = logging.getLogger('ptssam.evaluation_jobs')
router = APIRouter()

REPORT_VERSION = 'ptssam.report/v1'
CRITERIA = {'accuracy': 'ACCURACY', 'logic': 'LOGIC', 'persuasion': 'PERSUASIVENESS', 'attitude': 'ATTITUDE'}
TURN_KIND = {'QUESTION': 'MAIN', 'FOLLOWUP': 'FOLLOWUP', 'INTERRUPTION': 'INTERRUPTION'}
TERMINAL = ('SUCCEEDED', 'FAILED')

# 평가 작업 기록 (ai_records → ai_state 문서, PTSD-254). 작업 하나에 현재 시도 하나(새 시도가 오면 덮는다).
EVALUATION_JOBS = Table('be_evaluation_jobs')

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='eval-job')


class StoreUnavailable(RuntimeError):
    pass


# ---------------------------------------------------------------- config

def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, '') or default)
    except ValueError:
        return default


def heartbeat_sec() -> float:
    return max(0.05, _float_env('PTSSAM_EVAL_HEARTBEAT_SEC', 30.0))


def timeout_sec() -> float:
    return max(1.0, _float_env('PTSSAM_EVAL_TIMEOUT_SEC', 1800.0))


def poll_sec() -> float:
    return max(0.01, _float_env('PTSSAM_EVAL_POLL_SEC', 1.0))


def self_start_enabled() -> bool:
    return os.environ.get('PTSSAM_EVAL_SELF_START', 'off').strip().lower() in ('1', 'on', 'true', 'yes')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


# ---------------------------------------------------------------- job store

def _get(job_id: str) -> dict | None:
    try:
        return EVALUATION_JOBS.get(key(job_id))
    except RecordStoreUnavailable as exc:   # 저장소 문제 → 503 (BE 가 다시 보낸다)
        raise StoreUnavailable(str(exc)) from exc


def _update(job_id: str, attempt_no: int, **fields) -> bool:
    """Write only while `attempt_no` is still the job's current attempt (a newer attempt wins)."""
    try:
        return EVALUATION_JOBS.set(key(job_id), when=lambda row: row['attempt_no'] == attempt_no,
                                   updated_at=_now(), **fields)
    except RecordStoreUnavailable as exc:
        raise StoreUnavailable(str(exc)) from exc


def _sha(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def accept(body: dict, *, self_started: bool = False) -> tuple[int, dict, bool]:
    """(http status, response body, should_run). Applies 02 5.2 rules. Raises StoreUnavailable."""
    errors = be_contract.validate('evaluationJobRequest', body)
    if errors:
        return 422, {'error': {'code': 'INVALID_REQUEST', 'details': errors[:20]}}, False
    job_id, attempt = str(body['jobId']), int(body['attemptNo'])
    sha, now = _sha(body), _now()
    decision: dict = {}

    def change(row):
        decision.clear()
        if row is not None:
            if attempt == row['attempt_no']:
                if row['body_sha'] != sha:
                    decision['reply'] = (409, {'error': {'code': 'JOB_ID_CONFLICT'}}, False)
                else:
                    decision['reply'] = (202, {'jobId': job_id, 'attemptNo': attempt, 'status': row['status']}, False)
                return None
            if attempt < row['attempt_no']:
                decision['reply'] = (409, {'error': {'code': 'JOB_ID_CONFLICT'}}, False)
                return None
        base = row or {'job_id': job_id, 'self_started': int(self_started), 'created_at': now}
        return {**base, 'attempt_no': attempt, 'body_sha': sha, 'body_json': json.dumps(body, ensure_ascii=False),
                'session_id': str(body['sessionId']), 'status': 'QUEUED', 'started_at': None, 'heartbeat_at': None,
                'progress_done': 0, 'progress_total': 0, 'progress_percent': None,
                'error_code': None, 'result_json': None,
                'callback_status': None, 'updated_at': now}

    try:
        EVALUATION_JOBS.update(key(job_id), change)
    except RecordStoreUnavailable as exc:
        raise StoreUnavailable(str(exc)) from exc
    if 'reply' in decision:
        return decision['reply']
    return 202, {'jobId': job_id, 'attemptNo': attempt, 'status': 'QUEUED'}, True


def status_body(row: dict) -> dict:
    result = json.loads(row['result_json']) if row.get('result_json') else None
    progress = {'done': row['progress_done'], 'total': row['progress_total']}
    if row.get('progress_percent') is not None:
        progress['percent'] = row['progress_percent']
    body = {'jobId': row['job_id'], 'attemptNo': row['attempt_no'], 'status': row['status'],
            'startedAt': row['started_at'], 'heartbeatAt': row['heartbeat_at'],
            'progress': progress,
            'errorCode': row['error_code']}
    if row['status'] in TERMINAL and result is not None:
        body['report'] = result.get('report')
        body['reportVersion'] = result.get('reportVersion')
    return body


# ---------------------------------------------------------------- report → ptssam.report/v1

def _persona_id(value):
    text = str(value)
    return int(text) if text.isdigit() else text


def _persona_by_judge(project_id: str, state: dict | None = None) -> dict[str, Any]:
    """judge key → BE personaId. 세션 state에 기록된 실제 참여 위원 매핑을 최우선 사용하고,
    구버전 라운드(state에 매핑 없음)만 프로젝트 전체 첫 페르소나로 폴백한다."""
    out: dict[str, Any] = {}
    if isinstance(state, dict):
        for j in state.get('judges') or []:
            if isinstance(j, dict) and j.get('key') and j.get('persona_id') is not None:
                out[str(j['key'])] = _persona_id(j['persona_id'])
        for jkey, pid in (state.get('persona_by_judge') or {}).items():
            if pid is not None:
                out[str(jkey)] = _persona_id(pid)
    for be_id, info in sorted(be_registry.personas_for(project_id).items()):
        out.setdefault(info['judge_key'], _persona_id(be_id))
    return out


def _last_judgment(state: dict, root_id: str) -> dict | None:
    from . import rounds as R
    by_id = {item['id']: item for item in state.get('questions', [])}
    judged = [turn for turn in state.get('turns', [])
              if turn.get('judgment') and turn['question_id'] in by_id
              and R.thread_root(by_id[turn['question_id']]) == root_id]
    judged.sort(key=lambda turn: turn.get('seq') or 0)
    return judged[-1]['judgment'] if judged else None


def _nonneg_int(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(round(value))
    return None


def _turn_audio_duration_ms(turn: dict) -> int | None:
    """저장된 턴 음성 메타데이터에서 실제 WAV 길이(ms)를 읽는다(WAV 다운로드 없음, 미기록·실패·텍스트 턴은 None)."""
    parts = ((turn.get('answer') or {}).get('parts') or [])
    for part in reversed(parts):
        meta = part.get('audio')
        if isinstance(meta, dict):
            if meta.get('status') in ('pending', 'failed'):
                continue
            return _nonneg_int(meta.get('duration_ms'))
        if part.get('audio_file'):
            return _nonneg_int(part.get('audio_duration_ms'))
    return None


def _thread_turns(state: dict, root_id: str) -> list[dict]:
    from . import rounds as R
    by_id = {item['id']: item for item in state.get('questions', [])}
    turns = []
    for turn in sorted(state.get('turns', []), key=lambda t: t.get('seq') or 0):
        question = by_id.get(turn['question_id'])
        if question is None or R.thread_root(question) != root_id or not R.turn_answered(turn):
            continue
        turns.append({'turnId': turn['id'], 'kind': TURN_KIND.get(turn['kind'], turn['kind']),
                      # 원래 질문(쿠션어 없이). 쿠션어는 실시간 음성 · 자막에만 쓴다(cushions.py)
                      'question': turn.get('text') or turn.get('spoken_text'),
                      'transcript': (turn.get('answer') or {}).get('transcript') or '',
                      'audioStorageKey': None,
                      'audioDurationMs': _turn_audio_duration_ms(turn)})
    return turns


def _scores(question: dict, judge_persona: dict[str, Any]) -> dict:
    out = {}
    for ind, code in CRITERIA.items():
        cell = (question.get('scores') or {}).get(ind)
        if not cell or cell.get('avg') is None:   # v6 정확성 N/A(사실 주장 없음): 점수 없이 뺀다
            continue
        pid = lambda key: str(judge_persona.get(key, key))  # noqa: E731
        out[code] = {'byPersona': {pid(k): v for k, v in (cell.get('by_judge') or {}).items()},
                     'excludedPersonaIds': [pid(k) for k in cell.get('excluded') or []],
                     'protectedPersonaIds': [pid(k) for k in cell.get('protected') or []],
                     'value': cell.get('avg'), 'valueRounded': cell.get('avg'),   # PoC keeps only the integer mean
                     'reasons': {pid(k): v for k, v in (cell.get('reasons') or {}).items()}}
    return out


def _file_kinds(project_id: str) -> dict[str, str]:
    try:
        return {str(row['id']): row['kind'] for row in lab_store.list_project_files(project_id)}
    except Exception:
        return {}


def _evidence(refs: list[dict], file_ids: dict[str, str], kinds: dict[str, str]) -> list[dict]:
    out = []
    for ref in refs or []:
        if not isinstance(ref, dict) or not ref.get('quote'):
            continue
        source = ref.get('source_type') or kinds.get(str(ref.get('file_id')))
        id_map = None if (ref.get('be_chunk_id') is not None or ref.get('be_file_id')) else file_ids
        out.append(be_contract.evidence_ref({**ref, 'source_type': source}, id_map))
    return out


def to_report_v1(be_session_id: str, mode: str, state: dict, report: dict, project_id: str,
                 file_ids: dict[str, str] | None = None) -> dict:
    """PoC round report → 02 7.3 `report` (only what the PoC actually computes; no invented numbers)."""
    judge_persona = _persona_by_judge(project_id, state)
    by_id = {item['id']: item for item in state.get('questions', [])}
    reverse_files = {poc: be for be, poc in (file_ids or {}).items()}
    kinds = _file_kinds(project_id)
    questions = []
    for q in sorted(report.get('questions') or [], key=lambda q: q.get('no') or 0):
        root = by_id.get(q['question_id']) or {'id': q['question_id']}
        judgment = _last_judgment(state, q['question_id'])
        status = be_contract.update_status(judgment) if judgment else 'hold'   # unjudged = 확인 불가
        grade, resolution = be_contract.STATUS_GRADE[status]
        feedback = (judgment or {}).get('feedback')
        praise_short = str(q.get('praise_short') or '').strip()
        improve_short = str(q.get('improve_short') or '').strip()
        if feedback or praise_short or improve_short:
            merged_feedback = {**(feedback or {}), 'praise_short': praise_short, 'improve_short': improve_short}
            answer_feedback = be_contract.feedback_body(merged_feedback)
        else:
            answer_feedback = None
        topic = root.get('topic') or q.get('topic') or None
        asked_by = root.get('be_persona_id')
        if asked_by is None:
            asked_by = judge_persona.get(q.get('judge_key'), q.get('judge_key'))
        questions.append({
            'questionId': root.get('be_question_id'),
            'questionRef': be_contract.question_ref(root), 'no': q.get('no'),
            'topic': topic,
            'askedByPersonaId': asked_by,
            'itemKey': q.get('item_key'), 'grade': grade, 'resolution': resolution, 'updateStatus': status,
            'turns': _thread_turns(state, q['question_id']), 'scores': _scores(q, judge_persona),
            'feedback': str(q.get('feedback') or ''), 'improvedAnswer': str(q.get('model_answer') or ''),
            'answerFeedback': answer_feedback,
            'evidence': _evidence(q.get('evidence'), reverse_files, kinds),
            'claimChecks': [{'claim': c.get('claim'), 'verdict': str(c.get('verdict') or 'UNCLEAR').upper(),
                             'reason': c.get('reason'),
                             'evidence': (_evidence([c['evidence']], reverse_files, kinds) or [None])[0]
                             if c.get('evidence') else None} for c in q.get('claim_checks') or []],
            'audit': q.get('audit')})
    indicators = report.get('indicators') or {}
    summary = {code: (indicators.get(ind) or {}).get('avg') for ind, code in CRITERIA.items()
               if (indicators.get(ind) or {}).get('avg') is not None}
    weaknesses = [{'itemKey': row.get('item_key'), 'itemName': row.get('name'), 'points': row.get('points'),
                   'avg': {code: row.get(ind) for ind, code in CRITERIA.items()},
                   'questionRefs': [qq['questionRef'] for qq in questions if qq['itemKey'] == row.get('item_key')]}
                  for row in report.get('item_table') or [] if row.get('question_count')]
    returned_turns = [turn for item in questions for turn in (item.get('turns') or [])]
    returned_kinds = [turn.get('kind') for turn in returned_turns]
    counts = {'questions': returned_kinds.count('MAIN'),
              'followups': returned_kinds.count('FOLLOWUP'),
              'interruptions': returned_kinds.count('INTERRUPTION')}
    out = {'sessionId': str(be_session_id), 'mode': mode,
           'durationMs': int(round(float(report.get('duration_sec') or 0) * 1000)),
           'scale': {'min': 1, 'max': int(report.get('scale') or 10), 'criteria': list(CRITERIA.values()),
                     'aggregation': 'PLAIN_MEAN'},
           'summary': summary, 'summaryRounded': summary,
           'weakestCriterion': CRITERIA.get(report.get('lowest_indicator')),
           'questions': questions, 'weaknessesByRfpItem': weaknesses,
           'counts': counts, 'endReason': report.get('end_reason')}
    if report.get('rfp_score') is not None:
        out['rfpConvertedScore'] = {
            'total': report['rfp_score'], 'max': 100,
            'byItem': [{'itemKey': row.get('item_key'), 'points': row.get('points'), 'score': row.get('expected')}
                       for row in report.get('item_table') or [] if row.get('expected') is not None]}
    return out


# ---------------------------------------------------------------- runner

class _Failed(Exception):
    def __init__(self, code: str, message: str = ''):
        super().__init__(message or code)
        self.code = code


def _answered_roots(state: dict) -> int:
    return len({turn['question_id'] for turn in state.get('turns', []) if turn['kind'] == 'QUESTION' and turn.get('answer')})


def _round_report(round_id: str, deadline: float, progress: Callable[[int, int, int], None], *,
                  claim_retriever: ClaimRetriever | None = None) -> tuple[dict, dict, str]:
    """(state, report, project_id) using the existing round report pipeline. Ends the round if still open."""
    from . import rounds as R
    from .round_reports import generate_report, load_report, run_report_job
    row = R.get_round(round_id, None)
    if row is None:
        raise _Failed('SESSION_RECORD_NOT_FOUND', f'round {round_id} not found')
    owner, state = row['owner_id'], row['state']
    total = _answered_roots(state)
    report_started_here = threading.Event()

    def track_stage(percent: int, total: int) -> None:
        # 문항 수로 환산한 기존 응답과 별개로 단계 진행률을 그대로 저장한다.
        percent = max(0, min(99, percent))
        progress(total * percent // 100, total, percent)

    def run_with_be_evidence(rid: str, report_owner: str | None) -> None:
        report_started_here.set()
        run_report_job(rid, report_owner, claim_retriever=claim_retriever)

    if state['status'] in ('IN_PROGRESS', 'ENDED', 'REPORT_FAILED'):
        if not total:
            raise _Failed('SESSION_RECORD_NOT_FOUND', 'no answered question in this round')
        try:
            report_runner = run_with_be_evidence if claim_retriever is not None else None
            R.end_round(round_id, owner, duration_sec=None, reason=state.get('end_reason') or 'session_ended',
                        report_runner=report_runner)
        except R.RoundConflict as exc:
            raise _Failed('SESSION_RECORD_NOT_FOUND', str(exc)) from exc
    while True:
        row = R.get_round(round_id, None)
        if row is None:
            raise _Failed('SESSION_RECORD_NOT_FOUND', 'round disappeared')
        state = row['state']
        total = _answered_roots(state)
        if state['status'] == 'REPORTED':
            report = load_report(round_id)
            if report is None:
                raise _Failed('INTERNAL_ERROR', 'report missing')
            if (claim_retriever is not None and not report_started_here.is_set()
                    and report.get('claim_evidence_source') != 'BE'):
                # 이전 보고서의 BE 조회가 없거나 실패했으면 이번 시도에서 다시 평가한다.
                def report_progress(percent: int, stage: str) -> None:
                    if time.monotonic() > deadline:
                        raise _Failed('TIMEOUT', 'evaluation exceeded the time limit')
                    track_stage(percent, total)

                report, _ = generate_report(round_id, owner, report_progress, claim_retriever=claim_retriever)
            progress(total, total, 99)
            return state, report, row['project_id']
        if state['status'] == 'REPORT_FAILED':
            raise _Failed('EVALUATION_LLM_FAILED', str(state.get('report_error') or 'report failed'))
        track_stage(state.get('report_progress') or 0, total)
        if time.monotonic() > deadline:
            raise _Failed('TIMEOUT', 'evaluation exceeded the time limit')
        time.sleep(poll_sec())


def _default_poster(url: str, body: dict, headers: dict) -> int:
    request = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode(), method='POST',
                                     headers={'Content-Type': 'application/json', **headers})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


poster: Callable[[str, dict, dict], int] = _default_poster
sleep: Callable[[float], None] = time.sleep
CALLBACK_BACKOFF = (2.0, 5.0, 15.0)


def send_callback(job_id: str, attempt_no: int, result: dict) -> str:
    """POST the result to BE. 2xx/204 → DELIVERED, 409 → DROPPED_409 (late attempt, no retry),
    network error / 5xx → retried 2/5/15 s then FAILED_<code>. No base URL → SKIPPED (GET still serves it)."""
    base = os.environ.get('PTSSAM_BE_BASE_URL', '').rstrip('/')
    if not base:
        outcome = 'SKIPPED_NO_BASE_URL'
    else:
        token = os.environ.get('DOCUMENT_JOB_CALLBACK_TOKEN', '') or os.environ.get('PTSSAM_BE_CALLBACK_TOKEN', '')
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        url = f'{base}/api/internal/evaluation-jobs/{job_id}/result'
        outcome = 'FAILED'
        for attempt, delay in enumerate((0.0, *CALLBACK_BACKOFF)):
            if delay:
                sleep(delay)
            try:
                code = poster(url, result, headers)
            except Exception:
                logger.exception('evaluation callback %s attempt %d failed', job_id, attempt + 1)
                code = 0
            if 200 <= code < 300:
                outcome = 'DELIVERED'
                break
            if code == 409:
                logger.info('evaluation callback %s/%d rejected as stale (409); dropped', job_id, attempt_no)
                outcome = 'DROPPED_409'
                break
            if 400 <= code < 500:
                outcome = f'FAILED_{code}'
                break
            outcome = f'FAILED_{code}'
    _update(job_id, attempt_no, callback_status=outcome)
    return outcome


def _heartbeat_loop(job_id: str, attempt_no: int, stop: threading.Event) -> None:
    while not stop.wait(heartbeat_sec()):
        if not _update(job_id, attempt_no, heartbeat_at=_now()):
            return   # superseded


def run_job(job_id: str, attempt_no: int) -> dict | None:
    """Execute one attempt synchronously; returns the callback body (or None if superseded)."""
    row = _get(job_id)
    if row is None or row['attempt_no'] != attempt_no:
        return None
    body = json.loads(row['body_json'])
    now = _now()
    _update(job_id, attempt_no, status='RUNNING', started_at=now, heartbeat_at=now)
    stop = threading.Event()
    beat = threading.Thread(target=_heartbeat_loop, args=(job_id, attempt_no, stop), daemon=True,
                            name=f'eval-heartbeat-{job_id[:8]}')
    beat.start()
    deadline = time.monotonic() + timeout_sec()
    try:
        session = be_registry.session_for(body['sessionId'])
        if session is None:
            raise _Failed('SESSION_RECORD_NOT_FOUND', f"session {body['sessionId']} not linked")

        def progress(done: int, total: int, percent: int) -> None:
            _update(job_id, attempt_no, progress_done=done, progress_total=total,
                    progress_percent=percent, heartbeat_at=_now())

        report_options = {}
        linked = be_registry.project_for(body.get('projectId') or '')
        if flag_on('PTSSAM_BE_CHUNK_SEARCH_ENABLED') and not row['self_started']:
            if linked is None or linked[0] != session['project_id']:
                raise _Failed('SESSION_RECORD_NOT_FOUND', 'evaluation project does not match the linked round')
            report_options['claim_retriever'] = partial(
                be_chunk_search.evaluation_claim_evidence, body['projectId'], body['sessionId'])
        state, report, project_id = _round_report(session['round_id'], deadline, progress, **report_options)
        file_ids = linked[1] if linked else {}
        report_v1 = to_report_v1(body['sessionId'], body.get('mode') or session.get('mode') or 'PRACTICE',
                                 state, report, project_id, file_ids)
        if linked and linked[0] == project_id:
            from .be_initial_drafts import resolve_report_paragraphs
            resolve_report_paragraphs(report_v1, str(body['projectId']), project_id)
        result = {'attemptNo': attempt_no, 'status': 'SUCCEEDED', 'errorCode': None,
                  'reportVersion': REPORT_VERSION, 'report': report_v1}
        errors = be_contract.validate('evaluationJobResult', result)
        if errors:
            logger.error('evaluation result for %s violates contract v1.1: %s', job_id, errors[:5])
            raise _Failed('INTERNAL_ERROR', 'contract violation')
    except _Failed as exc:
        logger.warning('evaluation job %s/%d failed: %s (%s)', job_id, attempt_no, exc.code, exc)
        result = {'attemptNo': attempt_no, 'status': 'FAILED', 'errorCode': exc.code, 'reportVersion': None,
                  'report': None}
    except Exception:
        logger.exception('evaluation job %s/%d crashed', job_id, attempt_no)
        result = {'attemptNo': attempt_no, 'status': 'FAILED', 'errorCode': 'INTERNAL_ERROR', 'reportVersion': None,
                  'report': None}
    finally:
        stop.set()
    completed_progress = {'progress_percent': 100} if result['status'] == 'SUCCEEDED' else {}
    if not _update(job_id, attempt_no, status=result['status'], error_code=result['errorCode'], heartbeat_at=_now(),
                   result_json=json.dumps(result, ensure_ascii=False), **completed_progress):
        return None   # a newer attempt took over; discard
    send_callback(job_id, attempt_no, result)
    return result


def _spawn(job_id: str, attempt_no: int) -> None:
    _executor.submit(run_job, job_id, attempt_no)


def self_evaluate(be_session_id: str) -> str | None:
    """11/27 폴백: AI-generated jobId, attemptNo=1, same path and callback. Returns the jobId (None if not linked)."""
    session = be_registry.session_for(be_session_id)
    if session is None:
        logger.warning('self_evaluate: session %s is not linked to a round', be_session_id)
        return None
    project = next((be for be, poc in _project_links() if poc == session['project_id']), None)
    body = {'jobId': str(uuid.uuid4()), 'attemptNo': 1, 'sessionId': str(be_session_id),
            'projectId': project or session['project_id'], 'mode': session.get('mode') or 'PRACTICE',
            'endedAt': session.get('ended_at') or _now()}
    code, _, run = accept(body, self_started=True)
    if code != 202 or not run:
        return None
    _spawn(body['jobId'], 1)
    return body['jobId']


def _project_links() -> list[tuple[str, str]]:
    try:
        return be_registry.project_links()
    except Exception:
        return []


# ---------------------------------------------------------------- HTTP

def _authorized(request: Request) -> bool:
    token = os.environ.get('DOCUMENT_JOB_DISPATCH_TOKEN', '') or os.environ.get('PTSSAM_INTERNAL_TOKEN', '')
    if not token:
        return True
    return request.headers.get('authorization', '') == f'Bearer {token}'


def _unauthorized() -> JSONResponse:
    return JSONResponse({'error': {'code': 'UNAUTHORIZED'}}, status_code=401)


@router.post('/internal/evaluation-jobs')
async def submit(request: Request):
    if not _authorized(request):
        return _unauthorized()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({'error': {'code': 'INVALID_REQUEST', 'details': ['body is not JSON']}}, status_code=422)
    if not isinstance(body, dict):
        return JSONResponse({'error': {'code': 'INVALID_REQUEST', 'details': ['body must be an object']}},
                            status_code=422)
    try:
        code, response, run = accept(body)
    except StoreUnavailable:
        logger.exception('evaluation job store unavailable')
        return JSONResponse({'error': {'code': 'UNAVAILABLE'}}, status_code=503)
    if run:
        _spawn(str(body['jobId']), int(body['attemptNo']))
    return JSONResponse(response, status_code=code)


@router.get('/internal/evaluation-jobs/{job_id}')
async def get_job(job_id: str, request: Request, attemptNo: int | None = None):  # noqa: N803 (BE query name)
    if not _authorized(request):
        return _unauthorized()
    try:
        row = _get(job_id)
    except StoreUnavailable:
        return JSONResponse({'error': {'code': 'UNAVAILABLE'}}, status_code=503)
    if row is None or (attemptNo is not None and attemptNo != row['attempt_no']):
        return JSONResponse({'error': {'code': 'JOB_NOT_FOUND'}}, status_code=404)
    return status_body(row)


def _load_session_turn_wav(session_id: str, turn_id: str) -> bytes | None:
    from . import rounds, turn_audio
    rec = be_registry.session_for(session_id)
    if not rec or not rec.get('round_id'):
        return None
    round_id = rec['round_id']
    row = rounds.get_round(round_id, None)
    if row is None:
        return None
    turns = (row.get('state') or {}).get('turns') or []
    turn = next((t for t in turns if str(t.get('id') or '') == str(turn_id)), None)
    if turn is None:
        return None
    parts = ((turn.get('answer') or {}).get('parts') or [])
    for part in reversed(parts):
        meta = part.get('audio')
        if meta:
            data = turn_audio.load(meta)
            if data:
                return data
    path = rounds.audio_path(round_id, None, turn_id)
    return path.read_bytes() if path and path.is_file() else None


@router.get('/internal/sessions/{session_id}/turns/{turn_id}/audio')
async def get_turn_audio(session_id: str, turn_id: str, request: Request):
    if not _authorized(request):
        return _unauthorized()
    data = await asyncio.to_thread(_load_session_turn_wav, session_id, turn_id)
    if not data:
        return JSONResponse({'error': {'code': 'AUDIO_NOT_FOUND'}}, status_code=404)
    return Response(content=data, media_type='audio/wav')
