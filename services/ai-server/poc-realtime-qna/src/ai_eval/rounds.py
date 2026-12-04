"""v11 practice rounds (담당 B): /api/proposals/{id}/rounds and /api/rounds/...

A round is a `lab_sessions` row whose `state_json.kind == "round"`. Its question pool is a copy of
the proposal's `lab_projects.analysis_json.questions`; follow-ups generated during the round are
appended to it. Turn logic is ported from `lab_backend._answer` (Luna judgment, per-criterion
failure budget, dynamic follow-ups, verified similar-question propagation, per-question status).

Async design: the round's question set lives in a live store (`question_store`, Redis or memory). An answer
is recorded and the next eligible question is popped from the store immediately — no model call on the
request path. A background job then runs the accurate final STT, the Luna judgment and failure budget,
verified similar-question propagation (complete) or 2–3 generated follow-ups queued with a priority boost
(incomplete), and prefetches question TTS for the new top of the queue. Results land in the SQLite round
state (for the report and GET) and in the live set. The report waits (bounded) for pending judgments.
"""
from __future__ import annotations

import asyncio
import contextvars
import copy
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, wait as futures_wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import lab_store, modes, term_dictionary
from .ai_log import bind, log_context, set_log_fields
from .bedrock_gateway import GatewayConfigurationError, configured_gateway
from .decision_workflow import SessionDecisionWorkflow
from .embeddings import configured_embedding_provider
from .lab_auth import current_user
from .mariadb_vector_store import open_document_store, open_vector_store
from .question_generation import EvidenceExcerpt, QuestionGenerator
from .round_prompts import INTERRUPTION_PROMPT, NEXT_QUESTION_SELECT_PROMPT
from .question_store import ASKED, MAX_FAILURES, PENDING, POOL_SCORE_BAND, QuestionStoreUnavailable, open_question_store
from .session_policy import AnswerStatus, InputQuality, SessionFailureBudget

logger = logging.getLogger('ptssam.rounds')
router = APIRouter()

TIME_LIMIT_SEC = 1800
INTERRUPT_MIN_ELAPSED_SEC = 8
INTERRUPT_MIN_CHARS = 40
MAX_INTERRUPTIONS_PER_QUESTION = 1
SIMILARITY_THRESHOLD = 0.85
MAX_PROPAGATION_CANDIDATES = 5
MAX_DYNAMIC_FOLLOWUPS = 3        # generated follow-ups per incomplete answer
END_OF_SET_WAIT_SEC = 20          # set ran dry: wait this long for pending judgments to queue follow-ups
MAX_AUDIO_BYTES = 50 * 1024 * 1024
AUDIO_EXTENSIONS = {'.webm', '.ogg', '.oga', '.wav', '.mp3', '.m4a', '.mp4', '.aac', '.flac'}
AUDIO_TYPES = {'audio/webm': '.webm', 'video/webm': '.webm', 'audio/ogg': '.ogg', 'audio/wav': '.wav',
               'audio/x-wav': '.wav', 'audio/wave': '.wav', 'audio/mpeg': '.mp3', 'audio/mp4': '.m4a',
               'audio/x-m4a': '.m4a', 'audio/aac': '.aac', 'audio/flac': '.flac'}
REPORT_STAGES = ('답변을 글로 정리', '4개 지표로 채점', 'RFP 항목별 정리', '근거와 피드백 작성')
EVIDENCE_KEYS = ('file_id', 'source_type', 'locator', 'quote')
ASKED_KINDS = ('QUESTION', 'FOLLOWUP')
NOT_FOUND = '연습 회차를 찾을 수 없습니다.'


class RoundConflict(RuntimeError):
    """409: the request does not fit the round's current state."""


# ---------------------------------------------------------------- persistence helpers

def _owner() -> str | None:
    return current_user.get()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def get_project(project_id: str, owner: str | None) -> dict | None:
    return lab_store.get_proposal(project_id, owner)


def project_analysis(project: dict) -> dict:
    try:
        return json.loads(project.get('analysis_json') or '{}') or {}
    except json.JSONDecodeError:
        return {}


# 회차 = lab_sessions 문서(ai_records, PTSD-254) 중 state.kind == "round" 인 것. 제안이 삭제되면 보이지 않는다.

def _round_doc(row: dict | None, owner: str | None) -> dict | None:
    if row is None or (owner is not None and row.get('owner_id') != owner):
        return None
    project = lab_store.PROJECTS.get(lab_store.key(row['project_id'])) if row.get('project_id') else None
    if project is None or project.get('deleted_at') is not None:
        return None
    state = row.get('state') or {}
    if state.get('kind') != 'round':
        return None
    return {'id': row['id'], 'project_id': row['project_id'], 'owner_id': row.get('owner_id'), 'state': state}


def get_round(round_id: str, owner: str | None) -> dict | None:
    return _round_doc(lab_store.SESSIONS.get(lab_store.key(round_id)), owner)


def list_rounds(project_id: str, owner: str | None) -> list[dict]:
    """Rounds of one proposal, oldest first (by round_no)."""
    result = [doc for doc in (_round_doc(row, owner) for row in lab_store._sessions(project_id)) if doc]
    return sorted(result, key=lambda item: (item['state'].get('round_no') or 0, item['id']))


def _insert_round(round_id: str, project_id: str, owner: str | None, state: dict) -> None:
    now = lab_store._ts()
    json.dumps(state, ensure_ascii=False, allow_nan=False)        # 예전과 같이 NaN 같은 값은 거부
    if not lab_store.SESSIONS.insert(lab_store.key(round_id), {
            'id': round_id, 'project_id': project_id, 'owner_id': owner, 'state': state, 'created_at': now,
            'updated_at': now, 'seq': lab_store.now_seq()}):
        raise sqlite3.IntegrityError(f'round already exists: {round_id}')


def _write_state(round_id: str, owner: str | None, state: dict) -> bool:
    json.dumps(state, ensure_ascii=False, allow_nan=False)
    return lab_store.SESSIONS.set(lab_store.key(round_id), when=lambda row: row.get('owner_id') == owner,
                                  state=state, updated_at=lab_store._ts())


def get_report(round_id: str) -> dict | None:
    row = lab_store.REPORTS.get(lab_store.key(round_id))
    return row['report'] if row else None


def save_report(round_id: str, report: dict) -> None:
    json.dumps(report, ensure_ascii=False, allow_nan=False)
    lab_store.REPORTS.put(lab_store.key(round_id), {'session_id': round_id, 'report': report,
                                                    'updated_at': lab_store._ts()})


def file_names(project_id: str) -> dict[str, str]:
    """`lab_project_files.id -> filename`."""
    return {row['id']: row['filename'] for row in lab_store.list_project_files(project_id)}


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def round_lock(round_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(round_id, threading.Lock())


def update_state(round_id: str, owner: str | None, mutate: Callable[[dict], Any]) -> Any:
    """Read-modify-write a round's state under its lock (used by the report job for progress)."""
    with round_lock(round_id):
        row = get_round(round_id, owner)
        if row is None:
            raise KeyError(round_id)
        result = mutate(row['state'])
        _write_state(round_id, owner, row['state'])
        return result


def audio_root() -> Path:
    """`lab_store.data_root()/audio` (proposal deletion removes `<root>/<round_id>`); PTSSAM_AUDIO_DIR overrides."""
    override = os.environ.get('PTSSAM_AUDIO_DIR', '').strip()
    return Path(override).expanduser() if override else lab_store.data_root() / 'audio'


# ---------------------------------------------------------------- question / turn helpers

def evidence4(refs) -> list[dict[str, str]]:
    """Model-facing evidence: exactly the four contract keys (extra metadata such as `section` dropped)."""
    result = []
    for ref in refs or []:
        if isinstance(ref, dict) and str(ref.get('quote') or '').strip():
            item = {key: str(ref.get(key) or '') for key in EVIDENCE_KEYS}
            if item not in result:
                result.append(item)
    return result


def public_judges(judges: list[dict]) -> list[dict]:
    return [{key: judge.get(key) for key in ('key', 'name', 'focus', 'base_role', 'item_keys', 'points')} for judge in judges]


def _restore_be_evidence_refs(raw_refs) -> list[dict]:
    """BE questions.metadata.meta.evidenceRefs(camelCase) → AI 내부 evidence_refs(snake_case) 복원."""
    restored = []
    for ref in raw_refs or []:
        if not isinstance(ref, dict):
            continue
        quote = str(ref.get('quote') or '').strip()
        if not quote:
            continue
        file_id = str(ref.get('file_id') or ref.get('fileId') or '').strip()
        element_id = str(ref.get('element_id') or ref.get('elementId') or '').strip() or None
        locator = str(ref.get('locator') or element_id or '').strip()
        item: dict[str, Any] = {
            'file_id': file_id,
            'source_type': str(ref.get('source_type') or ref.get('fileType') or '').strip(),
            'locator': locator,
            'quote': quote,
        }
        if element_id is not None:
            item['element_id'] = element_id
        if ref.get('page') is not None:
            item['page'] = ref.get('page')
        logical_page = ref.get('logical_page') if ref.get('logical_page') is not None else ref.get('logicalPage')
        if logical_page is not None:
            item['logical_page'] = logical_page
        if isinstance(ref.get('bbox'), list) and len(ref['bbox']) == 4:
            item['bbox'] = list(ref['bbox'])
        char_start = ref.get('char_start') if ref.get('char_start') is not None else ref.get('charStart')
        char_end = ref.get('char_end') if ref.get('char_end') is not None else ref.get('charEnd')
        if char_start is not None:
            item['char_start'] = char_start
        if char_end is not None:
            item['char_end'] = char_end
        if ref.get('section'):
            item['section'] = str(ref['section'])
        if file_id and (ref.get('fileId') is not None or ref.get('be_file_id')):
            item['be_file_id'] = True
        restored.append(item)
    return restored


def _pool_questions(analysis: dict, judge_keys: list[str], project_id: str | None = None,
                    be_questions: list[dict] | None = None,
                    active_judges: list[dict] | None = None) -> list[dict]:
    raw_questions = analysis.get('questions') or []
    alias_by_base: dict[str, list[str]] = {}
    for judge in active_judges or []:
        if isinstance(judge, dict) and judge.get('key'):
            bkey = judge.get('base_judge_key') or judge['key']
            alias_by_base.setdefault(bkey, []).append(judge['key'])
    if be_questions:
        from . import be_contract
        by_ref = {
            be_contract.question_ref(q): q
            for q in raw_questions if isinstance(q, dict) and q.get('id')
        }
        merged = []
        for idx, row in enumerate(be_questions):
            if not isinstance(row, dict):
                continue
            text = str(row.get('text') or '').strip()
            if not text:
                continue
            meta = row.get('metadata') if isinstance(row.get('metadata'), dict) else {}
            nested = meta.get('meta') if isinstance(meta.get('meta'), dict) else {}
            ref = str(meta.get('questionRef') or '').strip()
            base = copy.deepcopy(by_ref[ref]) if ref and ref in by_ref else {}
            be_qid = str(row.get('questionId')) if row.get('questionId') is not None else None
            base['id'] = base.get('id') or ref or f'be-q-{be_qid or idx}'
            base['question_text'] = text
            base['be_question_id'] = be_qid
            be_pid = row.get('be_persona_id')
            if be_pid is None and row.get('personaId') is not None:
                pid_text = str(row.get('personaId'))
                be_pid = int(pid_text) if pid_text.isdigit() else pid_text
            if be_pid is not None:
                base['be_persona_id'] = be_pid
            if ref:
                base['question_ref'] = ref
            if row.get('priority') is not None:
                base['priority'] = row['priority']
            item_key = base.get('item_key') or meta.get('itemKey') or nested.get('itemKey')
            if isinstance(item_key, str) and item_key.strip():
                base['item_key'] = item_key.strip()
            criterion_key = base.get('criterion_key') or meta.get('criterionKey') or nested.get('criterionKey')
            if isinstance(criterion_key, str) and criterion_key.strip():
                base['criterion_key'] = criterion_key.strip()
            topic = meta.get('topic') or nested.get('topic') or base.get('topic')
            if isinstance(topic, str) and topic.strip():
                base['topic'] = topic.strip()[:25]
            crosswalk_id = base.get('crosswalk_id') or meta.get('crosswalkId') or nested.get('crosswalkId')
            if isinstance(crosswalk_id, str) and crosswalk_id.strip():
                base['crosswalk_id'] = crosswalk_id.strip()
            if not base.get('gap') and isinstance(nested.get('gap'), dict):
                base['gap'] = copy.deepcopy(nested['gap'])
            jkey = row.get('judge_key') or meta.get('judgeKey') or nested.get('judgeKey')
            if jkey and jkey in judge_keys:
                base['asker'] = jkey
                if jkey not in (base.get('expert_roles') or []):
                    base['expert_roles'] = [jkey, *(base.get('expert_roles') or [])]
            raw_ev = nested.get('evidenceRefs') or meta.get('evidenceRefs') or meta.get('evidence')
            restored_ev = _restore_be_evidence_refs(raw_ev)
            if restored_ev:
                # 같은 questionRef가 기존 analysis 풀에 있더라도 BE에 저장된 검증 근거(fileId·elementId·page)를 우선한다.
                base['evidence_refs'] = restored_ev
            elif not evidence4(base.get('evidence_refs')):
                base['evidence_refs'] = [{'source': 'be_questions', 'quote': text[:120]}]
            merged.append(base)
        raw_questions = merged
    if analysis.get('pipeline') == 'agents' and project_id:
        # 질문 세트 학습 신호: 신뢰도(현장 피드백) + 사용자 지수(이전 회차 미완료·보류) → 우선순위 재조정
        from . import question_set
        raw_questions = question_set.apply_learning(project_id, [q for q in raw_questions if isinstance(q, dict)])
    questions = []
    for raw in raw_questions:
        if not isinstance(raw, dict) or not raw.get('id') or not str(raw.get('question_text') or '').strip():
            continue
        item = copy.deepcopy(raw)
        item['criterion_key'] = str(item.get('criterion_key') or f"기타/{item['id']}")
        expanded_experts: list[str] = []
        for key in item.get('expert_roles') or []:
            if key in judge_keys and key not in expanded_experts:
                expanded_experts.append(key)
            for alias in alias_by_base.get(key) or []:
                if alias in judge_keys and alias not in expanded_experts:
                    expanded_experts.append(alias)
        item['expert_roles'] = expanded_experts
        if item.get('asker') not in judge_keys:
            item['asker'] = expanded_experts[0] if expanded_experts else judge_keys[0]
        try:
            item['priority'] = min(5, max(1, int(item.get('priority') or 3)))
        except (TypeError, ValueError):
            item['priority'] = 3
        item['origin'] = 'POOL'
        questions.append(item)
    _assign_queue_scores(questions)
    return questions


def _qa_group(item: dict):
    value = item.get('expected_qa_index')
    try:
        return (0, int(value))
    except (TypeError, ValueError):
        return (1, str(value))   # missing/odd index: its own group, after the numbered ones


def _assign_queue_scores(questions: list[dict]) -> None:
    """Order = priority band, then round-robin across expected Q&A groups (so a short practice covers every
    expected Q&A): score = priority*BAND + r*G + g, with g the group position and r the question's rank within
    its (priority, group) in pool order. Only grounded questions are queued."""
    groups = sorted({_qa_group(item) for item in questions})
    position = {group: index for index, group in enumerate(groups)}
    count = max(1, len(groups))
    ranks: dict[tuple, int] = {}
    for item in questions:
        if not evidence4(item.get('evidence_refs')):
            item['queue_score'] = None
            continue
        key = (item['priority'], _qa_group(item))
        rank = ranks.get(key, 0)
        ranks[key] = rank + 1
        item['queue_score'] = float(item['priority'] * POOL_SCORE_BAND + rank * count + position[_qa_group(item)])


def _question(state: dict, question_id: str) -> dict:
    return next(item for item in state['questions'] if item['id'] == question_id)


def thread_root(question: dict) -> str:
    return question.get('parent_question_id') or question['id']


def _turn(state: dict, turn_id: str | None) -> dict | None:
    return next((item for item in state['turns'] if item['id'] == turn_id), None) if turn_id else None


def _next_seq(state: dict) -> int:
    state['seq'] = state.get('seq', 0) + 1
    return state['seq']


def counts(state: dict) -> dict[str, int]:
    kinds = [turn['kind'] for turn in state.get('turns', [])]
    return {'questions': kinds.count('QUESTION'), 'followups': kinds.count('FOLLOWUP'),
            'interruptions': kinds.count('INTERRUPTION')}


def _add_turn(state: dict, *, kind: str, question: dict, text: str | None = None, judge_key: str | None = None,
              parent_turn_id: str | None = None, reason: str | None = None) -> dict:
    state['turn_seq'] = state.get('turn_seq', 0) + 1
    if kind == 'QUESTION':
        question_no = counts(state)['questions'] + 1
    else:
        parent = _turn(state, parent_turn_id)
        question_no = parent['question_no'] if parent else counts(state)['questions']
    turn = {'id': f"t{state['turn_seq']}", 'kind': kind, 'question_id': question['id'],
            'judge_key': judge_key or question['asker'], 'text': text or question['question_text'],
            'parent_turn_id': parent_turn_id, 'interrupt_reason': reason, 'answer': None, 'judgment': None,
            'question_no': question_no, 'seq': _next_seq(state), 'asked_at': _now()}
    modes.decorate_turn(state, turn, question)   # cushion phrase → `lead_in` · `spoken_text`; `text` stays the original
    state['turns'].append(turn)
    state['counts'] = counts(state)
    state['current_turn_id'] = turn['id']
    return turn


def public_turn(turn: dict | None) -> dict | None:
    if turn is None:
        return None
    return {'turn_id': turn['id'], 'kind': turn['kind'], 'judge_key': turn['judge_key'],
            'text': turn.get('spoken_text') or turn['text'], 'question_no': turn['question_no']}


def _turn_for_question(state: dict, question: dict) -> dict:
    root = question.get('parent_question_id')
    root_turn = next((turn for turn in state['turns'] if turn['kind'] == 'QUESTION' and turn['question_id'] == root), None)
    if root and root_turn:
        return _add_turn(state, kind='FOLLOWUP', question=question, parent_turn_id=root_turn['id'])
    return _add_turn(state, kind='QUESTION', question=question)


def _asked_ids(state: dict) -> set[str]:
    return {turn['question_id'] for turn in state['turns'] if turn['kind'] in ASKED_KINDS}


# ---------------------------------------------------------------- background work & TTS prefetch

_BG = ThreadPoolExecutor(max_workers=int(os.environ.get('PTSSAM_ROUND_BG_WORKERS', '6')), thread_name_prefix='round-bg')
# 보고서용 최종 STT(음성 저장 + Deepgram REST, 턴당 3~11초 대기)는 따로 돌려 판단 · 다음 질문 고르기 작업이 밀리지 않게 한다.
_STT_POOL = ThreadPoolExecutor(max_workers=int(os.environ.get('PTSSAM_ROUND_STT_WORKERS', '2')),
                               thread_name_prefix='round-stt')
_TTS_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix='round-tts')
_bg_futures: dict[str, set[tuple[str, Future]]] = {}
_bg_guard = threading.Lock()
_prefetched: OrderedDict[tuple[str, str], None] = OrderedDict()
_tts_futures: set[Future] = set()
_prefetch_guard = threading.Lock()


def _guarded(fn: Callable[..., Any], *args) -> Any:
    try:
        return fn(*args)
    except Exception:
        logger.exception('round background job %s failed', getattr(fn, '__name__', fn))
        return None


def _background(round_id: str, kind: str, fn: Callable[..., Any], *args) -> Future:
    pool = _STT_POOL if kind == 'stt' else _BG
    future = pool.submit(contextvars.copy_context().run, _guarded, fn, *args)
    entry = (kind, future)
    with _bg_guard:
        _bg_futures.setdefault(round_id, set()).add(entry)

    def done(_):
        with _bg_guard:
            _bg_futures.get(round_id, set()).discard(entry)
    future.add_done_callback(done)
    return future


def wait_background(round_id: str, *, kinds: tuple[str, ...] | None = None, timeout: float | None = None) -> bool:
    """Wait for this round's background jobs (optionally only some kinds). True when none are left."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        with _bg_guard:
            futures = [f for kind, f in _bg_futures.get(round_id, set()) if kinds is None or kind in kinds]
        if not futures:
            return True
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            return False
        futures_wait(futures, timeout=remaining)


def _synthesize(text: str, judge_key: str | None, tts: tuple[str, str] | None = None) -> bytes:
    from ..web_demo import synthesize_judge_question  # lazy: web_demo imports this module's router
    if tts:   # custom-mode persona voice/instructions (modes.resolve_tts)
        return synthesize_judge_question(text, judge_key, voice=tts[0], instructions=tts[1])
    return synthesize_judge_question(text, judge_key)


def _prefetch_one(text: str, judge_key: str | None, tts: tuple[str, str] | None = None) -> None:
    try:
        if tts:
            _synthesize(text, judge_key, tts)
        else:
            _synthesize(text, judge_key)
    except Exception:
        logger.warning('question TTS prefetch failed', exc_info=True)


def prefetch_audio(items, *, wait: bool = False) -> list[Future]:
    """Warm the question-TTS cache for likely next turns. Failures are ignored; duplicates are skipped."""
    if os.environ.get('PTSSAM_TTS_PREFETCH', 'on').strip().lower() == 'off':
        return []
    futures = []
    for text, judge_key, *extra in items:
        tts = extra[0] if extra else None
        if not text:
            continue
        key = (text, judge_key or '', tts or ())
        with _prefetch_guard:
            if key in _prefetched:
                continue
            _prefetched[key] = None
            while len(_prefetched) > 512:
                _prefetched.popitem(last=False)
        if wait:
            _prefetch_one(text, judge_key, tts)
        else:
            future = _TTS_POOL.submit(contextvars.copy_context().run, _prefetch_one, text, judge_key, tts)
            with _prefetch_guard:
                _tts_futures.add(future)
            future.add_done_callback(lambda f: _tts_futures.discard(f))
            futures.append(future)
    return futures


def wait_prefetch(timeout: float | None = None) -> None:
    with _prefetch_guard:
        futures = list(_tts_futures)
    if futures:
        futures_wait(futures, timeout=timeout)


def _speech(question: dict | None, judge_key: str | None = None, round_id: str | None = None) -> tuple | None:
    if not question:
        return None
    return modes.speech_item(round_id, question['question_text'], judge_key or question.get('asker'))


# ---------------------------------------------------------------- vectors / evidence

def retrieve_evidence(doc_namespace: str | list[str] | None, query_text: str, *, limit: int = 6) -> list[dict]:
    """Proposal evidence near `query_text` (full metadata kept, e.g. `section`). Fail-soft.
    `doc_namespace`: per-file namespaces (list) since phase 2, or one legacy namespace."""
    if not doc_namespace or not query_text.strip():
        return []
    try:
        provider = configured_embedding_provider()
        query = provider.embed([query_text[:2000]])[0]
        store = open_document_store(doc_namespace, model_id=provider.model_id, dimensions=provider.dimensions)
        return [dict(match['metadata']) for match in store.query(vector=query.vector, filters={}, limit=limit)
                if isinstance(match.get('metadata'), dict)]
    except Exception:
        logger.exception('evidence retrieval failed; continuing with question evidence only')
        return []


def _question_store(state: dict, namespace: str, provider):
    is_round = namespace.startswith('q:')
    return open_vector_store(namespace=namespace, model_id=provider.model_id, dimensions=provider.dimensions,
                             kind='QUESTION', project_id=state['project_id'],
                             session_id=state['round_id'] if is_round else None)


def _index_dynamic(state: dict, questions: list[dict], provider) -> None:
    if not questions:
        return
    vectors = provider.embed([item['question_text'] for item in questions])
    _question_store(state, f"q:{state['round_id']}", provider).upsert_many([
        (item['id'], vector.vector, {'question_id': item['id'], 'criterion_key': item['criterion_key'],
                                     'question_text': item['question_text'], 'origin': 'DYNAMIC'})
        for item, vector in zip(questions, vectors, strict=True)])


def _similar_candidates(state: dict, current: dict) -> list[tuple[dict, float]]:
    """Cosine >= 0.85 neighbours of the answered question over the proposal pool (`pq:<project_id>`) and
    this round's follow-ups (`q:<round_id>`). Only nominates; Luna verification happens in the background."""
    provider = configured_embedding_provider()
    query = provider.embed([current['question_text']])[0]
    by_id = {item['id']: item for item in state['questions']}
    asked = _asked_ids(state) | {current['id']}
    status = state.get('question_status', {})
    best: dict[str, float] = {}
    for namespace in (f"pq:{state['project_id']}", f"q:{state['round_id']}"):
        try:
            matches = _question_store(state, namespace, provider).query(
                vector=query.vector, filters={}, limit=MAX_PROPAGATION_CANDIDATES + 10)
        except Exception:
            logger.exception('question vector search failed for %s', namespace)
            continue
        for match in matches:
            question_id = (match.get('metadata') or {}).get('question_id') or match['vector_id']
            if (match['score'] >= SIMILARITY_THRESHOLD and question_id in by_id and question_id not in asked
                    and status.get(question_id) != 'complete'):
                best[question_id] = max(best.get(question_id, -1.0), match['score'])
    ranked = sorted(best.items(), key=lambda item: (-item[1], item[0]))[:MAX_PROPAGATION_CANDIDATES]
    return [(copy.deepcopy(by_id[question_id]), score) for question_id, score in ranked]


def _propagation_job(round_id: str, owner: str | None, current: dict, transcript: str,
                     candidates: list[tuple[dict, float]]) -> list[dict]:
    """Verify similar-question candidates with Luna (server guard decides), then apply under the round lock."""
    def verify(candidate):
        question, score = candidate
        try:
            decision, _ = workflow.verify_similarity_candidate(
                candidate_question_id=question['id'], candidate_criterion_key=question['criterion_key'],
                answered_criterion_key=current['criterion_key'], answer_transcript=transcript,
                candidate_question_text=question['question_text'], cosine_similarity=round(score, 4))
            return question, decision
        except Exception:
            logger.exception('similarity verification failed for %s', question['id'])
            return question, None

    results: list = []
    try:
        workflow = SessionDecisionWorkflow(configured_gateway())
        with ThreadPoolExecutor(max_workers=max(1, len(candidates))) as pool:
            results = list(pool.map(bind(verify), candidates))
    except Exception:
        logger.exception('similarity verification batch failed')
    records = []
    store = _store()

    def apply(state):
        for question, decision in results:
            if decision is None:
                continue
            record = {'source_question_id': current['id'], 'question_id': question['id'],
                      'question_text': question['question_text'], 'cosine_similarity': decision['cosine_similarity'],
                      'semantic_relation': decision['semantic_relation'], 'propagated': decision['propagate_status'],
                      'reason': decision['reason']}
            # Atomic in the live set: only a still-unasked question becomes complete (asked ones keep their judgment).
            if decision['propagate_status'] and store.mark_complete_if_unasked(round_id, question['id']):
                state.setdefault('question_status', {})[question['id']] = 'complete'
            elif decision['propagate_status']:
                record['propagated'] = False
                record['reason'] += ' 검증이 끝나기 전에 이미 질문해 그 답변의 판정을 유지합니다.'
            records.append(record)
        state.setdefault('propagations', []).extend(records)
    try:
        update_state(round_id, owner, apply)
    except KeyError:
        pass
    return records


def _join_answer(answer: dict) -> None:
    parts = answer['parts']
    answer['transcript'] = ' '.join(p['transcript'].strip() for p in parts if p['transcript'].strip())
    live = ' '.join(p.get('live_transcript', p['transcript']).strip() for p in parts
                    if p.get('live_transcript', p['transcript']).strip())
    if live != answer['transcript']:
        answer['live_transcript'] = live
    else:
        answer.pop('live_transcript', None)
    # 용어 사전 교정: 채점은 교정된 transcript로, 교정 전 최종 STT 원문(raw_transcript)과 적용한 교정 목록은 따로 둔다.
    raw = ' '.join(p.get('raw_transcript', p['transcript']).strip() for p in parts
                   if p.get('raw_transcript', p['transcript']).strip())
    corrections = [item for p in parts for item in p.get('stt_corrections') or []]
    if raw != answer['transcript'] or corrections:
        answer['raw_transcript'] = raw
        answer['stt_corrections'] = corrections
    else:
        answer.pop('raw_transcript', None)
        answer.pop('stt_corrections', None)


def judge_text(answer: dict | None) -> str:
    """판단(luna)이 읽는 답변 글자. 음성 회차 part(judge_on=live)는 실시간 전사(live_transcript)만 쓰고, 보고서용 최종
    전사가 먼저 끝나 transcript 가 바뀌었어도 판단 입력은 바뀌지 않는다. 그 밖의 part 는 예전처럼 transcript."""
    texts = []
    for part in (answer or {}).get('parts') or []:
        text = part.get('live_transcript', part['transcript']) if part.get('judge_on') == 'live' else part['transcript']
        if text.strip():
            texts.append(text.strip())
    return ' '.join(texts)


def _record_answer(state: dict, turn: dict, transcript: str, duration_sec: float, audio_file: str | None) -> dict:
    part = {'transcript': transcript, 'duration_sec': round(float(duration_sec or 0), 1), 'audio_file': audio_file,
            'seq': _next_seq(state), 'at': _now()}
    answer = turn.get('answer') or {'transcript': '', 'duration_sec': 0.0, 'audio_file': None, 'parts': []}
    answer['parts'].append(part)
    _join_answer(answer)
    answer['duration_sec'] = round(sum(p['duration_sec'] for p in answer['parts']), 1)
    if audio_file:
        answer['audio_file'] = audio_file
    answer['partial'] = False
    turn['answer'] = answer
    return part


# ---------------------------------------------------------------- final transcription (background)

def _final_stt_model() -> str:
    """답변 최종 STT 모델. 기본값은 faster-whisper 가 설치돼 있을 때만 faster-whisper-turbo 이고, 아니면 off 다.
    운영 이미지는 faster-whisper 를 넣지 않는다(음성 회차 STT 는 Deepgram). 실험할 때는 `--extra stt-lab` 으로 설치한다."""
    raw = os.environ.get('PTSSAM_FINAL_STT_MODEL')
    if raw is not None:
        return raw.strip()
    import importlib.util
    return 'faster-whisper-turbo' if importlib.util.find_spec('faster_whisper') else 'off'


def _final_stt_enabled() -> bool:
    return _final_stt_model() not in ('', 'off')


def _apply_final_transcript(turn: dict, seq: int, text: str, raw: str | None = None,
                            corrections: list[dict] | None = None) -> None:
    part = next((p for p in (turn.get('answer') or {}).get('parts', []) if p['seq'] == seq), None)
    if part is None:
        return
    if text:
        part.setdefault('live_transcript', part['transcript'])
        part['transcript'] = text
        part['final_stt'] = 'done'
        if corrections:
            part['raw_transcript'] = raw if raw is not None else text
            part['stt_corrections'] = corrections
        else:
            part.pop('raw_transcript', None)
            part.pop('stt_corrections', None)
    else:
        part['final_stt'] = 'failed'  # keep the live transcript
    _join_answer(turn['answer'])


def _env_on(name: str, default: str = 'on') -> bool:
    return os.environ.get(name, default).strip().lower() not in ('', 'off', '0', 'false', 'no')


def _dictionary_transcript(project_id: str | None, audio_bytes: bytes) -> tuple[str, str, list[dict]]:
    """최종 STT + 제안 용어 사전: (교정된 전사, 교정 전 원문, 적용한 교정). 실패하면 ('', '', []).

    교정(PTSSAM_STT_CORRECTION)은 기본으로 켜고, Whisper 힌트(PTSSAM_STT_HOTWORDS)는 기본으로 끈다: 실녹음에서
    힌트가 긴 답변 뒷부분을 잘라 먹거나 수치를 바꾸는 일이 있었다(term_dictionary 모듈 설명). 힌트가 없으면
    예전과 같은 호출(_final_transcript(audio_bytes))이다.
    """
    dictionary = term_dictionary.load_dictionary(project_id) if project_id else term_dictionary.Dictionary()
    hotwords = dictionary.terms if dictionary and _env_on('PTSSAM_STT_HOTWORDS', 'off') else None
    raw = _final_transcript(audio_bytes, hotwords=hotwords) if hotwords else _final_transcript(audio_bytes)
    if not raw or not dictionary or not _env_on('PTSSAM_STT_CORRECTION'):
        return raw, raw, []
    try:
        text, corrections = term_dictionary.correct_transcript(raw, dictionary)
    except Exception:
        logger.exception('term correction failed; keeping the raw final transcript')
        return raw, raw, []
    return text, raw, corrections


def _round_project(round_id: str, owner: str | None) -> str | None:
    row = get_round(round_id, owner)
    return row['project_id'] if row else None


def _final_stt_job(round_id: str, owner: str | None, turn_id: str, seq: int, data: bytes) -> None:
    with log_context(round_id=round_id, turn_id=turn_id, purpose='final_stt'):
        text, raw, corrections = _dictionary_transcript(_round_project(round_id, owner), data)

    def apply(state):
        turn = _turn(state, turn_id)
        if turn is not None:
            _apply_final_transcript(turn, seq, text, raw, corrections)
    try:
        update_state(round_id, owner, apply)
    except KeyError:
        pass


def ensure_final_transcripts(round_id: str, owner: str | None, *, timeout: float = 30.0) -> None:
    """Before scoring: wait (bounded) for pending judgments/STT, then transcribe any part still pending from its file."""
    wait_background(round_id, kinds=('judge', 'stt'), timeout=timeout)  # judgment jobs run the final STT first
    row = get_round(round_id, owner)
    if row is None:
        return
    pending = [(turn['id'], part) for turn in row['state']['turns']
               for part in (turn.get('answer') or {}).get('parts', []) if part.get('final_stt') == 'pending']
    for turn_id, part in pending:
        if part.get('judge_on') == 'live':
            # 음성 회차: 작업이 사라졌으면(파드 재시작 등) 저장해 둔 턴 음성으로 다시 전사한다. 음성도 없으면 failed(실시간 전사 유지).
            from . import turn_audio
            wav = turn_audio.load(part.get('audio'))
            _voice_final_job(round_id, owner, turn_id, part['seq'], wav or b'', store=False)
            continue
        audio_file = part.get('audio_file')
        path = audio_root() / round_id / str(audio_file or '')
        data = path.read_bytes() if audio_file and path.is_file() else b''
        _final_stt_job(round_id, owner, turn_id, part['seq'], data)


# ---------------------------------------------------------------- voice rounds: live (judgment) / final (report)
#
# 음성 회차(WS, session_turns)는 STT 를 두 갈래로 쓴다(deepgram_stt 모듈 설명):
#   ① 실시간 전사(스트리밍) → part.live_transcript → 판단(luna). 판단은 최종 전사를 기다리지 않고, 다시 돌리지도 않는다.
#   ② 턴 음성(WAV) 저장 + Deepgram REST(문서 keyterm, 후처리 OFF) → part.final_transcript → 보고서(terra).
# part 기록: judge_on='live', live_transcript, final_transcript, final_stt(pending|done|failed),
#            stt={'live': {...}, 'final': {...}}, audio={'store','key','bytes','status','stored_at'}.
# transcript 는 "지금 쓸 수 있는 최선"(최종 전사가 끝나면 그것, 아니면 실시간 전사)이라 보고서 코드는 그대로 읽는다.

def voice_final_stt() -> str:
    """PTSSAM_VOICE_FINAL_STT: deepgram(DEEPGRAM_API_KEY 가 있으면 기본) | off."""
    from . import deepgram_stt
    raw = os.environ.get('PTSSAM_VOICE_FINAL_STT', '').strip().lower()
    if raw == 'off':
        return 'off'
    return 'deepgram' if deepgram_stt.configured() else 'off'


def _voice_final_transcript(project_id: str | None, wav: bytes) -> dict:
    """② 보고서용 최종 전사: Deepgram REST + 제안 용어 사전 keyterm. 실험 11번처럼 후처리 교정은 끈다
    (PTSSAM_VOICE_FINAL_CORRECTION=on 이면 켠다). 실패하면 text=''."""
    from . import deepgram_stt
    dictionary = term_dictionary.load_dictionary(project_id) if project_id else term_dictionary.Dictionary()
    keyterms = deepgram_stt.final_keyterms(dictionary.terms if dictionary else ())
    try:
        result = deepgram_stt.transcribe_bytes_detailed(wav, keyterms)
    except Exception as exc:
        logger.warning('voice final STT failed (%s); keeping the live transcript', type(exc).__name__)
        return {'text': '', 'raw': '', 'corrections': [], 'info': {'engine': 'deepgram-rest', 'error': type(exc).__name__,
                                                                   'keyterms': len(keyterms)}}
    text, corrections = result['text'], []
    if text and dictionary and _env_on('PTSSAM_VOICE_FINAL_CORRECTION', 'off'):
        try:
            text, corrections = term_dictionary.correct_transcript(text, dictionary)
        except Exception:
            logger.exception('term correction failed; keeping the raw final transcript')
            text, corrections = result['text'], []
    info = {'engine': 'deepgram-rest', 'keyterms': result['keyterms'], 'model_versions': result['model_versions'],
            'stt_ms': result['stt_ms']}
    return {'text': text, 'raw': result['text'], 'corrections': corrections, 'info': info}


def _voice_final_job(round_id: str, owner: str | None, turn_id: str, seq: int, wav: bytes, *, store: bool = True) -> None:
    """'stt' 작업(_STT_POOL): 턴 음성 저장 ∥ 최종 전사 → part 반영. 판단 결과는 건드리지 않는다."""
    from . import turn_audio
    with log_context(round_id=round_id, turn_id=turn_id, purpose='final_stt'):
        row = get_round(round_id, owner)
        if row is None:
            return
        part = next((p for p in ((_turn(row['state'], turn_id) or {}).get('answer') or {}).get('parts', [])
                     if p['seq'] == seq), None)
        meta = (part or {}).get('audio')
        saved: dict = {}
        saver = None
        if store and wav and isinstance(meta, dict) and meta.get('status') == 'pending':
            def save():
                started = time.perf_counter()
                try:
                    turn_audio.save(meta, wav)
                    saved.update(status='stored', stored_at=_now(), save_ms=round((time.perf_counter() - started) * 1000))
                except Exception as exc:
                    logger.warning('could not store turn audio %s (%s)', meta.get('key'), type(exc).__name__)
                    saved.update(status='failed', error=type(exc).__name__)
            saver = threading.Thread(target=contextvars.copy_context().run, args=(save,), daemon=True,
                                     name='turn-audio-save')
            saver.start()
        final_on = (part or {}).get('final_stt') == 'pending' and voice_final_stt() != 'off'
        result = _voice_final_transcript(row['project_id'], wav) if final_on and wav else None
        if saver is not None:
            saver.join()

    def apply(state):
        turn = _turn(state, turn_id)
        target = next((p for p in ((turn or {}).get('answer') or {}).get('parts', []) if p['seq'] == seq), None)
        if target is None:
            return
        if saved and isinstance(target.get('audio'), dict):
            target['audio'].update(saved)
        if target.get('final_stt') != 'pending':
            return
        if result is None or not result['text']:
            target['final_stt'] = 'failed'          # 실시간 전사를 보고서에 그대로 쓴다
            if result is not None:
                target.setdefault('stt', {})['final'] = result['info']
            _join_answer(turn['answer'])
            return
        _apply_final_transcript(turn, seq, result['text'], result['raw'], result['corrections'])
        target['final_transcript'] = result['text']
        target.setdefault('stt', {})['final'] = result['info']
    try:
        update_state(round_id, owner, apply)
    except KeyError:
        pass


def _prepare_voice_part(round_id: str, owner: str | None, part: dict, turn_id: str, wav: bytes | None,
                        live_stt: dict | None) -> Callable[[], Any] | None:
    """음성 회차 part 에 실시간/최종 구분 기록을 붙이고, 'stt' 작업을 예약할 함수를 돌려준다(음성이 없으면 None)."""
    from . import turn_audio
    part['judge_on'] = 'live'
    part['live_transcript'] = part['transcript']
    part['stt'] = {'live': dict(live_stt or {})}
    if not wav:
        return None
    meta = turn_audio.describe(round_id, part['seq'], turn_id, len(wav), duration_ms=turn_audio.wav_duration_ms(wav))
    if meta is not None:
        part['audio'] = meta
    if voice_final_stt() != 'off':
        part['final_stt'] = 'pending'
    if meta is None and part.get('final_stt') != 'pending':
        return None
    seq = part['seq']
    return lambda: _background(round_id, 'stt', _voice_final_job, round_id, owner, turn_id, seq, wav)


def attach_part_audio(round_id: str, owner: str | None, *, turn_id: str, audio: bytes,
                      live_stt: dict | None = None) -> bool:
    """끼어들기로 끊긴 턴: interrupt_check 가 실시간 partial 로 남긴 마지막 part 에 턴 음성을 붙이고 최종 전사를 예약한다.
    (끊기기 직전까지 한 말이 partial 에 빠졌어도 보고서에는 최종 전사로 들어간다.) 붙였으면 True."""
    with round_lock(round_id):
        row = get_round(round_id, owner)
        if row is None:
            return False
        state = row['state']
        turn = _turn(state, turn_id)
        parts = ((turn or {}).get('answer') or {}).get('parts') or []
        part = parts[-1] if parts else None
        if part is None or part.get('judge_on') == 'live' or part.get('audio') or part.get('audio_file'):
            return False
        job = _prepare_voice_part(round_id, owner, part, turn_id, audio, live_stt)
        _join_answer(turn['answer'])
        _write_state(round_id, owner, state)
    if job is not None:
        job()
    return True


# ---------------------------------------------------------------- turn processing

def _dynamic_request(state: dict, current: dict, transcript: str, judgment: dict) -> dict:
    return {'current': copy.deepcopy(current), 'transcript': transcript, 'missing_points': list(judgment['missing_points']),
            'asked_texts': [t['text'] for t in state['turns'] if t['kind'] in ASKED_KINDS],
            'doc_namespace': state.get('doc_namespace')}


def _generate_dynamic(request: dict, gateway) -> list[dict]:
    """LLM follow-ups for the missing points (same criterion, asker, experts, RFP item as the current question)."""
    current, transcript = request['current'], request['transcript']
    evidence = evidence4(current.get('evidence_refs'))
    extra = retrieve_evidence(request['doc_namespace'],
                              '\n'.join([current['question_text'], *request['missing_points'], transcript[:500]]))
    evidence = (evidence + [item for item in evidence4(extra) if item not in evidence])[:12]
    generated = QuestionGenerator(gateway).generate_dynamic_questions(
        criterion_key=current['criterion_key'], current_question=current['question_text'],
        answer_transcript=transcript, missing_points=request['missing_points'],
        evidence=[EvidenceExcerpt(**item) for item in evidence], already_asked=request['asked_texts'])
    return dynamic_additions(current, generated.data)


def dynamic_additions(current: dict, batch: dict) -> list[dict]:
    """Validated dynamicQuestionBatch -> round questions (same criterion, asker, experts, RFP item as current)."""
    return [{**item, 'id': str(uuid.uuid4()), 'asker': current['asker'],
             'expert_roles': list(current.get('expert_roles') or []), 'item_key': current.get('item_key'),
             'parent_question_id': thread_root(current), 'expected_qa_index': current.get('expected_qa_index'),
             'origin': 'DYNAMIC', 'priority': min(5, max(1, int(item.get('priority') or 3)))}
            for item in batch['questions'] if item['criterion_key'] == current['criterion_key']]


def agent_followup_additions(current: dict, drafts: list[dict]) -> list[dict]:
    """질문 업데이트 에이전트의 추가 질문 초안 -> round questions (same criterion, asker, RFP item as current)."""
    batch = {'questions': [{'question_text': draft['question_text'], 'criterion_key': current['criterion_key'],
                            'purpose': draft.get('purpose') or draft.get('purpose_type', ''),
                            'purpose_type': draft.get('purpose_type'), 'question_type': draft.get('purpose_type'),
                            'model_answer': draft.get('model_answer', ''), 'attitude': current.get('attitude', 'NEUTRAL'),
                            'priority': 1, 'evidence_refs': draft['evidence_refs']} for draft in drafts]}
    additions = dynamic_additions(current, batch)
    for item in additions:
        item['category'] = current.get('category') or {'key': current.get('asker'), 'name': ''}
        item['crosswalk_id'] = current.get('crosswalk_id')
    return additions


def _followup_additions(round_id: str, owner: str | None, state: dict, request: dict, gateway) -> list[dict]:
    """The follow-up generation node body: the bounded agent when PTSSAM_AGENT_FOLLOWUP is on (falls back to
    _generate_dynamic on any failure), otherwise exactly _generate_dynamic."""
    from . import agent_loop
    if not agent_loop.flag_on('PTSSAM_AGENT_FOLLOWUP'):
        return _generate_dynamic(request, gateway)
    from . import agent_nodes
    return agent_nodes.followups_with_agent(request, gateway, agent_nodes.round_followup_sources(
        round_id, owner, state.get('project_id'), request['doc_namespace']))[0]


def _insert_dynamic(state: dict, current_id: str, additions: list[dict]) -> list[dict]:
    known = {item['question_text'].strip() for item in state['questions']}
    additions = [item for item in additions if item['question_text'].strip() not in known]
    ids = [item['id'] for item in state['questions']]
    position = ids.index(current_id) + 1 if current_id in ids else len(ids)
    state['questions'][position:position] = additions
    return additions


def _store():
    return open_question_store()


def _sync_store(state: dict):
    """The live question set for this round; rebuilt from the SQLite state if it is gone (restart, TTL)."""
    store = _store()
    round_id = state['round_id']
    if not store.exists(round_id):
        asked = _asked_ids(state)
        known = state.get('question_status', {})
        statuses = {item['id']: known.get(item['id']) or (ASKED if item['id'] in asked else PENDING)
                    for item in state['questions']}
        store.load(round_id, state['questions'], statuses=statuses, failures=state.get('failure_counts', {}))
    return store


def _deferred_ids(state: dict) -> list[str]:
    """Judgments lag behind: a criterion whose known failures plus still-pending judgments could reach the
    2-failure limit is deferred (not dropped) until those judgments land."""
    pending: dict[str, int] = {}
    for turn in state['turns']:
        if turn.get('judgment_status') == 'pending':
            key = _question(state, turn['question_id'])['criterion_key']
            pending[key] = pending.get(key, 0) + 1
    failures = state.get('failure_counts', {})
    risky = {key for key, count in pending.items() if failures.get(key, 0) + count >= MAX_FAILURES}
    return [item['id'] for item in state['questions'] if item['criterion_key'] in risky]


def _last_asker(state: dict) -> str | None:
    asked = [turn for turn in state['turns'] if turn['kind'] in ASKED_KINDS]
    return asked[-1]['judge_key'] if asked else None


def _rule_pick(state: dict, store, exclude: list[str]) -> dict | None:
    """Rule fallback: lowest queue score, except that a pool question by the same judge as the previous turn
    yields to the next of the top 3 by another judge (follow-ups keep their asker and go first)."""
    round_id = state['round_id']
    candidates = store.peek(round_id, 3, exclude=exclude)
    if candidates:
        last = _last_asker(state)
        pick = candidates[0]
        if pick.get('origin') != 'DYNAMIC' and pick.get('asker') == last:
            pick = next((item for item in candidates[1:] if item.get('asker') != last and item.get('origin') != 'DYNAMIC'),
                        pick)
        taken = store.take(round_id, pick['id'])
        if taken is not None:
            return taken
    return store.pop_next(round_id, exclude=exclude)


def _pop_turn(state: dict, store) -> dict | None:
    """Hand out the next question immediately. No model call: Luna's pre-selection (`next`, computed in the
    background) is used if it is still eligible, otherwise the rule-based queue order."""
    round_id = state['round_id']
    exclude = _deferred_ids(state)
    question, chosen = None, None
    if _next_select_enabled():
        chosen = store.get_next(round_id)
        if chosen:
            store.clear_next(round_id)
            if chosen['id'] not in exclude:
                question = store.take(round_id, chosen['id'])
    selected_by = 'luna' if question is not None else 'rule'
    if question is None:
        question = _rule_pick(state, store, exclude)
    if question is None:
        state['current_turn_id'] = None
        return None
    turn = _turn_for_question(state, _question(state, question['id']))
    turn['selected_by'] = selected_by          # admin traces only (not in GET /api/rounds turns)
    if selected_by == 'luna' and chosen.get('reason'):
        turn['selection_reason'] = chosen['reason']
    return turn


# ---------------------------------------------------------------- next-question pre-selection (Luna, async)

def _next_select_enabled() -> bool:
    return os.environ.get('PTSSAM_NEXT_SELECT', 'on').strip().lower() != 'off'


def _next_select_schema(ids: list[str]) -> dict:
    return {'type': 'object', 'additionalProperties': False, 'required': ['question_id', 'reason'],
            'properties': {'question_id': {'type': 'string', 'enum': ids}, 'reason': {'type': 'string'}}}


def next_select_collect(round_id: str, owner: str | None) -> dict:
    """Snapshot for the selector: top-N eligible candidates (rule order) + round context. No model call."""
    row = get_round(round_id, owner)
    if row is None or row['state']['status'] != 'IN_PROGRESS':
        return {'candidates': []}
    state, store = row['state'], _store()
    version = store.version(round_id)
    count = max(2, int(os.environ.get('PTSSAM_NEXT_SELECT_CANDIDATES', '6')))
    candidates = store.peek(round_id, count, exclude=_deferred_ids(state))
    asked = [turn for turn in state['turns'] if turn['kind'] in ASKED_KINDS]
    distribution = {judge['key']: 0 for judge in state['judges']}
    for turn in asked:
        distribution[turn['judge_key']] = distribution.get(turn['judge_key'], 0) + 1
    answered = [turn for turn in asked if turn.get('answer')]
    last = answered[-1] if answered else None
    status = state.get('question_status', {})
    unresolved = sorted({_question(state, qid)['criterion_key'] for qid, value in status.items() if value != 'complete'})
    payload = {
        'judges': [{'key': judge['key'], 'name': judge.get('name'), 'focus': judge.get('focus')} for judge in state['judges']],
        'last_answer': ({'question': last['text'], 'judge_key': last['judge_key'],
                         'answer': judge_text(last['answer'])[:400],
                         'judgment': ({'status': last['judgment']['status'],
                                       'missing_points': last['judgment'].get('missing_points', [])[:3]}
                                      if last.get('judgment') else None)} if last else None),
        'current_question': ({'text': asked[-1]['text'], 'judge_key': asked[-1]['judge_key']} if asked else None),
        'asked_so_far': [{'judge_key': t['judge_key'], 'kind': t['kind'],
                          'criterion_key': _question(state, t['question_id'])['criterion_key']} for t in asked[-12:]],
        'judge_distribution': distribution,
        'unresolved_criteria': unresolved[:12],
        'candidates': [{'id': item['id'], 'question_text': item['question_text'], 'asker': item.get('asker'),
                        'criterion_key': item['criterion_key'], 'expected_qa_index': item.get('expected_qa_index'),
                        'item_key': item.get('item_key'), 'priority': item.get('priority'),
                        'is_followup': item.get('origin') == 'DYNAMIC', 'is_gap': item.get('origin') == 'GAP'}
                       for item in candidates]}
    return {'candidates': candidates, 'version': version, 'payload': payload}


def next_select_call(payload: dict, candidates: list[dict]) -> dict:
    """One Luna call (session_updates, reasoning low). Invalid/late answers are reported, never applied."""
    set_log_fields(purpose='next_question_select')
    ids = [item['id'] for item in candidates]
    started = time.perf_counter()
    result = configured_gateway().generate_json(
        task='session_updates', schema_name='ptssam_next_question_select', schema=_next_select_schema(ids),
        system_prompt=NEXT_QUESTION_SELECT_PROMPT, payload=payload)
    elapsed = time.perf_counter() - started
    choice = result.data.get('question_id')
    if elapsed > float(os.environ.get('PTSSAM_NEXT_SELECT_TIMEOUT_SEC', '8')):
        return {'status': 'timeout', 'question_id': choice, 'elapsed_sec': round(elapsed, 2)}
    if choice not in ids:
        return {'status': 'invalid', 'question_id': choice}
    return {'status': 'selected', 'question_id': choice, 'reason': str(result.data.get('reason') or '')[:200],
            'elapsed_sec': round(elapsed, 2)}


def next_select_store(round_id: str, choice: dict, version: int, candidates: list[dict]) -> bool:
    """Save as `next` only if the queue did not change meanwhile (follow-ups landing invalidate it)."""
    if choice.get('status') != 'selected':
        logger.info('round %s next-question selection not applied: %s', round_id, choice.get('status'))
        return False
    stored = _store().set_next(round_id, choice['question_id'], version, choice.get('reason') or '')
    if stored:
        question = next(item for item in candidates if item['id'] == choice['question_id'])
        prefetch_audio([_speech(question, round_id=round_id)])
    return stored


def _next_select_job(round_id: str, owner: str | None, trigger: str) -> None:
    with log_context(round_id=round_id, purpose='next_question_select'):
        try:
            from .round_graphs import run_next_question_graph  # lazy: round_graphs imports this module
            run_next_question_graph(round_id, owner, trigger)
        except KeyError:
            pass
        except Exception:
            logger.warning('next-question selection failed for round %s (rule order is used)', round_id, exc_info=True)


def _schedule_next_select(round_id: str, owner: str | None, trigger: str) -> None:
    if _next_select_enabled():
        _background(round_id, 'select', _next_select_job, round_id, owner, trigger)


def _prefetch_queue(state_or_rid, n: int = 2) -> None:
    round_id = state_or_rid if isinstance(state_or_rid, str) else state_or_rid['round_id']
    try:
        prefetch_audio([_speech(item, round_id=round_id) for item in _store().peek(round_id, n)])
    except Exception:
        logger.warning('could not prefetch the next questions', exc_info=True)


def _no_response_judgment(criterion_key: str) -> dict:
    return {'status': AnswerStatus.INCOMPLETE.value, 'criterion_key': criterion_key, 'satisfied_points': [],
            'missing_points': [], 'rationale': '답변이 없었습니다.', 'confidence': 1.0}


def _judge_job(round_id: str, owner: str | None, turn_id: str, part_seq: int | None, audio_bytes: bytes | None,
               allow_followups: bool) -> None:
    """Async judgment of one answered QUESTION/FOLLOWUP turn; updates the live set and the SQLite state.

    a) accurate final STT  b) Luna judgment + failure budget  c) complete -> verified propagation
    d) incomplete -> 2–3 generated follow-ups queued with a priority boost  e) prefetch the new queue top.
    """
    with log_context(round_id=round_id, turn_id=turn_id, purpose='final_stt'):
        _judge_job_body(round_id, owner, turn_id, part_seq, audio_bytes, allow_followups)


# Judge-job steps. The final STT runs first (outside the graph); round_graphs.judge_graph then wires the rest as
# LangGraph nodes from the transcript: (answer_judgment ∥ similarity_candidates)
#   → (similarity_propagation | followup_generation | -) → [next_question_select] → tts_prefetch.

def judge_step_final_stt(round_id: str, owner: str | None, turn_id: str, part_seq: int | None,
                         audio_bytes: bytes | None) -> str:
    """Accurate final STT of the submitted part (when there is audio); returns the turn's answer transcript —
    the judge graph's input. A failed STT keeps the live transcript (part final_stt='failed'), which is then
    judged as a valid transcript, so STT failures never count against the failure budget."""
    set_log_fields(purpose='final_stt')
    if audio_bytes and part_seq is not None and _final_stt_enabled():
        text, raw, corrections = _dictionary_transcript(_round_project(round_id, owner), audio_bytes)
        update_state(round_id, owner, lambda state: _apply_final_transcript(_turn(state, turn_id), part_seq, text,
                                                                            raw, corrections))
    return _turn_context(round_id, owner, turn_id)[3]


def _turn_context(round_id: str, owner: str | None, turn_id: str) -> tuple[dict, dict, dict, str]:
    row = get_round(round_id, owner)
    if row is None:
        raise KeyError(round_id)
    state = row['state']
    turn = _turn(state, turn_id)
    current = _question(state, turn['question_id'])
    return state, turn, current, judge_text(turn.get('answer')).strip()


def _judgment_inputs(state: dict, turn: dict, current: dict) -> tuple[str, list[dict]]:
    """Question text + evidence for the Luna judgment. For an RFP-vs-proposal gap question (origin GAP), the
    discrepancy is spelled out so "complete" requires reconciling it, not just talking about the topic."""
    evidence = evidence4(current.get('evidence_refs'))
    gap = _question(state, thread_root(current)).get('gap')
    if not isinstance(gap, dict):
        return turn['text'], evidence
    refs = evidence4([gap.get('rfp_ref')] + list(gap.get('proposal_refs') or []))
    evidence = (evidence + [ref for ref in refs if ref not in evidence])[:12]
    text = (f"{turn['text']}\n\n[확인할 RFP-제안서 불일치 ({gap.get('status')})] RFP 요구: {gap.get('requirement')} / "
            f"불일치 내용: {gap.get('reason')}\n판정 기준: 답변이 이 불일치를 인정하고 RFP와 제안서 내용을 맞게 대조해 "
            f"설명하며 현실적인 보완책을 제시해야 complete입니다. 주제만 언급하거나 불일치가 없다고 하면 incomplete입니다.")
    return text, evidence


def judge_step_judgment(round_id: str, owner: str | None, turn_id: str, transcript: str | None = None) -> dict:
    """Luna judgment + failure budget, recorded in the live set and the SQLite state. `transcript` is the graph
    input (from judge_step_final_stt); None reads the turn's current transcript."""
    state, turn, current, stored = _turn_context(round_id, owner, turn_id)
    transcript = stored if transcript is None else transcript.strip()
    set_log_fields(project_id=state['project_id'], purpose='answer_judgment')
    drafts: list[dict] = []
    agent_summary = None
    if transcript:
        question_text, evidence = _judgment_inputs(state, turn, current)
        # 용어 사전(상한 있음): 용어를 잘못 받아 적었어도 의미가 분명하면 unclassified 대신 의미로 판정하게 한다.
        terms = term_dictionary.judge_terms(term_dictionary.load_dictionary(state.get('project_id')))
        updated = _question_update(round_id, owner, state, current, question_text, transcript, evidence, terms)
        if updated is not None:
            judgment, drafts, agent_summary = updated
        else:
            judgment, _ = SessionDecisionWorkflow(configured_gateway()).judge_answer(
                question_id=current['id'], criterion_key=current['criterion_key'], question_text=question_text,
                answer_transcript=transcript, evidence=evidence, **({'term_dictionary': terms} if terms else {}))
    else:
        judgment = _no_response_judgment(current['criterion_key'])
    status = AnswerStatus(judgment['status'])
    store = _sync_store(state)   # rebuilt from SQLite if the live set vanished (TTL, restart)

    def record(state):
        live_turn = _turn(state, turn_id)
        budget = SessionFailureBudget(_counts=dict(state.get('failure_counts', {})))
        failure = (budget.record(criterion_key=current['criterion_key'], input_quality=InputQuality.VALID_TRANSCRIPT,
                                 answer_status=status) if transcript else
                   budget.record(criterion_key=current['criterion_key'], input_quality=InputQuality.NO_RESPONSE))
        state['failure_counts'] = budget.snapshot()
        store.record_failure(round_id, current['criterion_key'], budget.count_for(current['criterion_key']))
        state.setdefault('question_status', {})[current['id']] = status.value
        store.set_status(round_id, current['id'], status.value)
        live_turn['judgment'] = judgment
        live_turn['judgment_status'] = 'done'
        live_turn['judgment_notices'] = [failure.reason]
        if agent_summary is not None:
            live_turn['question_update'] = {'mode': agent_summary.get('mode'),
                                            'tool_calls': agent_summary.get('tool_calls'),
                                            'fallback_reason': agent_summary.get('fallback_reason'),
                                            'latency_ms': agent_summary.get('latency_ms')}
            state.setdefault('agent_followups', {})[turn_id] = drafts
        _reprioritize_after_judgment(state, store, current, status.value)
        return failure
    failure = update_state(round_id, owner, record)
    _record_question_stats(state, current, status.value, bool(transcript))
    return {'status': status.value, 'judgment': judgment, 'has_transcript': bool(transcript),
            'blocked': failure.related_questions_blocked, 'agent_followups': len(drafts)}


def _question_update_enabled(state: dict) -> bool:
    from .agents import agents_enabled
    return state.get('pipeline') == 'agents' and agents_enabled('PTSSAM_AGENT_QUESTION_UPDATE')


def _question_update(round_id: str, owner: str | None, state: dict, current: dict, question_text: str,
                     transcript: str, evidence: list[dict], terms) -> tuple[dict, list[dict], dict] | None:
    """질문 업데이트 에이전트 (luna): judgment + feedback + follow-up drafts, or None (legacy judgment runs)."""
    if not _question_update_enabled(state):
        return None
    from . import agent_nodes, agents
    set_log_fields(purpose='question_update')
    project = get_project(state.get('project_id'), owner) if state.get('project_id') else None
    crosswalk = project_analysis(project).get('crosswalk') or [] if project else []

    def asked() -> list[str]:
        row = get_round(round_id, owner)
        live = row['state'] if row else state
        return [t['text'] for t in live['turns'] if t['kind'] in ASKED_KINDS] + \
            [q['question_text'] for q in live['questions'] if q.get('origin') == 'DYNAMIC']
    budget = min(MAX_DYNAMIC_FOLLOWUPS, modes.followup_budget(state, current, thread_root(current)))
    try:
        return agents.run_question_update(
            configured_gateway(), current=current, question_text=question_text, transcript=transcript,
            evidence=evidence, search=agent_nodes.vector_search(state.get('doc_namespace')), crosswalk=crosswalk,
            asked=asked, followup_budget=budget, term_dictionary=terms or None, flow=f'round:{round_id}')
    except GatewayConfigurationError:
        raise
    except Exception:
        logger.exception('question-update agent failed for round %s; legacy judgment', round_id)
        return None


def _reprioritize_after_judgment(state: dict, store, current: dict, status: str) -> None:
    """우선순위 갱신 (같은 회차 안): 완료 → 같은 평가 항목의 남은 질문을 한 단계 뒤로, 미완료·보류 → 앞으로."""
    if state.get('pipeline') != 'agents' or current.get('origin') == 'DYNAMIC':
        return
    try:
        from . import question_set
        ids = question_set.sibling_ids(state, current)
        scores = question_set.shifted_scores(state, ids, +1 if status == 'complete' else -1)
        if not scores:
            return
        store.reprioritize(state['round_id'], scores)
        for item in state['questions']:
            if item['id'] in scores:
                item['queue_score'] = scores[item['id']]
        state.setdefault('priority_updates', []).append(
            {'question_id': current['id'], 'status': status, 'moved': len(scores),
             'direction': 'later' if status == 'complete' else 'sooner', 'at': _now()})
    except Exception:
        logger.warning('in-round reprioritisation failed', exc_info=True)


def _record_question_stats(state: dict, current: dict, status: str, has_transcript: bool) -> None:
    """질문 세트 누적 지표(판정 유무 · 사용자 지수의 근거). Pool questions only; never raises."""
    if state.get('pipeline') != 'agents' or current.get('origin') == 'DYNAMIC' or not state.get('project_id'):
        return
    try:
        from .interfaces import open_doc_store
        doc_store = open_doc_store()
        doc_store.record_judgment(state['project_id'], current['id'], current.get('question_text', ''),
                                  status if has_transcript else 'incomplete', state.get('round_id'))
    except Exception:
        logger.warning('question stats update failed', exc_info=True)


def judge_step_similar_candidates(round_id: str, owner: str | None, turn_id: str) -> list[dict] | None:
    """Nominate similar-question candidates (embedding search; depends only on the answered question), run in
    parallel with the Luna judgment. Never raises: None means "not computed" and propagation searches itself."""
    set_log_fields(purpose='similarity_propagation')
    try:
        state, _, current, _ = _turn_context(round_id, owner, turn_id)
        return [{'id': question['id'], 'score': score} for question, score in _similar_candidates(state, current)]
    except Exception:
        logger.warning('similar-question nomination failed for round %s; propagation will retry', round_id,
                       exc_info=True)
        return None


def _refresh_candidates(state: dict, current: dict, nominated: list[dict]) -> list[tuple[dict, float]]:
    """Re-apply _similar_candidates' state filters to candidates nominated before the judgment finished."""
    by_id = {item['id']: item for item in state['questions']}
    asked = _asked_ids(state) | {current['id']}
    status = state.get('question_status', {})
    return [(copy.deepcopy(by_id[item['id']]), item['score']) for item in nominated
            if item['id'] in by_id and item['id'] not in asked and status.get(item['id']) != 'complete']


def judge_step_propagation(round_id: str, owner: str | None, turn_id: str, transcript: str | None = None,
                           nominated: list[dict] | None = None) -> int:
    set_log_fields(purpose='similarity_propagation')
    state, _, current, stored = _turn_context(round_id, owner, turn_id)
    transcript = stored if transcript is None else transcript.strip()
    candidates = (_similar_candidates(state, current) if nominated is None
                  else _refresh_candidates(state, current, nominated))
    if candidates:
        _propagation_job(round_id, owner, current, transcript, candidates)
    return len(candidates)


def judge_step_followups(round_id: str, owner: str | None, turn_id: str, judgment: dict,
                         transcript: str | None = None) -> int:
    set_log_fields(purpose='followup_generation')
    state, _, current, stored = _turn_context(round_id, owner, turn_id)
    transcript = stored if transcript is None else transcript.strip()
    # 우호도별 꼬리 질문 상한(modes.FOLLOWUP_POLICY): 우호 적게, 공격 많게. 남은 몫이 없으면 생성 호출도 안 한다.
    budget = min(MAX_DYNAMIC_FOLLOWUPS, modes.followup_budget(state, current, thread_root(current)))
    if budget <= 0:
        return 0
    drafts = (state.get('agent_followups') or {}).get(turn_id)
    if drafts:      # 질문 업데이트 에이전트가 판정과 함께 만든 추가 질문
        additions = agent_followup_additions(current, drafts)
    else:
        additions = _followup_additions(round_id, owner, state, _dynamic_request(state, current, transcript, judgment),
                                        configured_gateway())
    additions = additions[:budget]
    store = _sync_store(state)

    def enqueue(state):
        if state['status'] != 'IN_PROGRESS':
            return []
        room = modes.followup_budget(state, current, thread_root(current))   # re-checked on the live state (races)
        inserted = _insert_dynamic(state, current['id'], additions[:room])
        store.add_followups(round_id, inserted)  # boosted: asked before any pool question
        return inserted
    inserted = update_state(round_id, owner, enqueue)
    if inserted:
        _index_dynamic(state, inserted, configured_embedding_provider())
    return len(inserted)


def judge_step_prefetch(round_id: str) -> None:
    set_log_fields(purpose='tts_prefetch')
    _prefetch_queue(round_id)


def _traced_final_stt(round_id: str, owner: str | None, turn_id: str, part_seq: int | None,
                      audio_bytes: bytes | None) -> str:
    """judge_step_final_stt + one admin flow-trace row (it used to be a judge-graph node)."""
    from . import flow_trace
    started, t0 = flow_trace.ai_log._now(), time.perf_counter()
    context = {'flow': 'round', 'kind': 'voice', 'step': 'final_stt', 'started_at': started,
               'input': {'part_seq': part_seq, 'audio': audio_bytes}, 'round_id': round_id, 'turn_id': turn_id}
    try:
        transcript = judge_step_final_stt(round_id, owner, turn_id, part_seq, audio_bytes)
    except Exception as exc:
        flow_trace.record_step(**context, status='ERROR', error=f'{type(exc).__name__}: {exc}',
                               latency_ms=round((time.perf_counter() - t0) * 1000))
        raise
    flow_trace.record_step(**context, output={'transcript_chars': len(transcript)},
                           latency_ms=round((time.perf_counter() - t0) * 1000))
    return transcript


def _judge_job_body(round_id: str, owner: str | None, turn_id: str, part_seq: int | None, audio_bytes: bytes | None,
                    allow_followups: bool) -> None:
    from .round_graphs import run_judge_graph  # lazy: round_graphs imports this module
    store = _store()
    started = time.perf_counter()
    try:
        # Final STT before the graph (same 'judge' job, so wait_background/ensure_final_transcripts still cover it).
        transcript = _traced_final_stt(round_id, owner, turn_id, part_seq, audio_bytes)
        result = run_judge_graph(round_id, owner, turn_id, transcript, allow_followups)
        logger.info('round %s judged %s: %s in %dms', round_id, turn_id, result.get('status'),
                    round((time.perf_counter() - started) * 1000))
    except KeyError:
        pass
    except Exception:
        logger.exception('async judgment failed for round %s turn %s', round_id, turn_id)

        def mark_failed(state):
            live_turn = _turn(state, turn_id)
            if live_turn is not None and live_turn.get('judgment_status') == 'pending':
                live_turn['judgment_status'] = 'failed'
        try:
            update_state(round_id, owner, mark_failed)
        except KeyError:
            pass
    finally:
        try:
            store.change_jobs(round_id, -1)
        except Exception:
            logger.warning('could not update the pending-judgment counter', exc_info=True)


def _schedule_judgment(state: dict, turn: dict, part: dict | None, audio_bytes: bytes | None, *,
                       allow_followups: bool, owner: str | None, store) -> Callable[[], Any]:
    """Mark the turn as awaiting judgment; return the scheduler to call after the state is saved."""
    turn['judgment'] = None
    turn['judgment_status'] = 'pending'
    turn['judge_allow_followups'] = allow_followups   # kept so a lost job can be re-run after a restart
    store.change_jobs(state['round_id'], 1)
    round_id, turn_id = state['round_id'], turn['id']
    seq = part['seq'] if part is not None and part.get('final_stt') == 'pending' else None
    return lambda: _background(round_id, 'judge', _judge_job, round_id, owner, turn_id, seq, audio_bytes, allow_followups)


def _live_jobs(round_id: str, kind: str) -> bool:
    with _bg_guard:
        return any(job_kind == kind for job_kind, _ in _bg_futures.get(round_id, set()))


def _recover_orphan_judgments(state: dict, owner: str | None, store) -> list:
    """After a restart, judgments left 'pending' have no worker any more: re-run them (and reset the store's
    pending-job counter, which survives in Redis) so they do not stay pending or hold criteria back forever."""
    round_id = state['round_id']
    if _live_jobs(round_id, 'judge'):
        return []
    orphans = [turn for turn in state['turns'] if turn.get('judgment_status') == 'pending']
    stale = store.pending_jobs(round_id)
    if stale != len(orphans):
        store.change_jobs(round_id, len(orphans) - stale)
    jobs = []
    for turn in orphans:
        parts = (turn.get('answer') or {}).get('parts', [])
        part = next((p for p in reversed(parts) if p.get('final_stt') == 'pending' and p.get('audio_file')), None)
        path = audio_root() / round_id / str(part['audio_file']) if part else None
        data = path.read_bytes() if path and path.is_file() else None
        seq = part['seq'] if part and data else None
        allow = turn.get('judge_allow_followups', True)
        logger.warning('round %s: re-running the lost judgment of %s', round_id, turn['id'])
        jobs.append(lambda turn_id=turn['id'], seq=seq, data=data, allow=allow:
                    _background(round_id, 'judge', _judge_job, round_id, owner, turn_id, seq, data, allow))
    return jobs


def recover_interrupted_rounds() -> dict[str, int]:
    """Server start-up: background work dies with the process, so resume it for every owner's rounds.

    * in-progress rounds with judgments left `pending` -> re-run those judgments (`_recover_orphan_judgments`)
    * rounds stuck in REPORTING (the report thread was killed) -> re-run the report job (it waits for judgments)
    Each round is handled on its own; a failure is logged and the scan continues."""
    summary = {'judgments': 0, 'reports': 0, 'failed': 0}
    try:
        rows = [doc for doc in (_round_doc(row, None) for row in lab_store._sessions()) if doc]
    except Exception:   # never block server start-up
        logger.exception('round recovery scan failed')
        return {**summary, 'failed': 1}
    for row in rows:
        try:
            state = row['state']
            round_id, owner = row['id'], row['owner_id']
            pending = any(turn.get('judgment_status') == 'pending' for turn in state.get('turns', []))
            stuck_report = state.get('status') == 'REPORTING'
            if not stuck_report and (state.get('status') != 'IN_PROGRESS' or not pending):
                continue
            with round_lock(round_id):
                live = get_round(round_id, owner)
                if live is None:
                    continue
                state = live['state']
                jobs = _recover_orphan_judgments(state, owner, _sync_store(state)) if pending else []
            _run_jobs(jobs)
            summary['judgments'] += len(jobs)
            if state.get('status') == 'REPORTING':
                from .round_reports import run_report_job
                logger.warning('round %s: re-running the report interrupted by a restart', round_id)
                _spawn(run_report_job, round_id, owner)
                summary['reports'] += 1
        except Exception:
            summary['failed'] += 1
            logger.exception('could not recover round %s after restart', row['id'])
    if any(summary.values()):
        logger.warning('round recovery after restart: %s', summary)
    return summary


def _run_jobs(jobs: list) -> None:
    for job in jobs:
        try:
            job()
        except Exception:
            logger.exception('could not schedule round background job')


def wait_for_judgments(round_id: str, timeout: float = 30.0) -> bool:
    return wait_background(round_id, kinds=('judge', 'stt'), timeout=timeout)


# ---------------------------------------------------------------- operations (sync, run in threads)

def start_round(project_id: str, owner: str | None, options: dict | None = None) -> dict:
    project = get_project(project_id, owner)
    if project is None:
        raise KeyError('제안서를 찾을 수 없습니다.')
    analysis = project_analysis(project)
    if (project.get('status') or 'READY') != 'READY' or not analysis.get('questions'):
        raise RoundConflict('제안서 분석이 끝난 뒤에 연습을 시작할 수 있습니다.')
    judges = [judge for judge in analysis.get('judges') or [] if isinstance(judge, dict) and judge.get('key')]
    if not judges:
        raise RoundConflict('심사위원 구성이 없어 연습을 시작할 수 없습니다. 제안서를 다시 분석해 주세요.')
    store = _store()
    store.ping()  # a configured Redis that is down fails here (503), never silently
    all_judge_keys = [judge['key'] for judge in judges]
    participant_judges = [
        copy.deepcopy(j) for j in ((options or {}).get('participant_judges') or [])
        if isinstance(j, dict) and j.get('key')
    ]
    active_judges = participant_judges if participant_judges else copy.deepcopy(judges)
    active_keys = [judge['key'] for judge in active_judges]
    pool_judge_keys = list(dict.fromkeys([*all_judge_keys, *active_keys]))
    pooled = _pool_questions(
        analysis, pool_judge_keys, project_id, (options or {}).get('be_questions'),
        active_judges=participant_judges or None,
    )
    if participant_judges:
        effective_analysis = {**analysis, 'judges': active_judges, 'questions': pooled}
    else:
        effective_analysis = analysis
    mode_state = modes.prepare_round(effective_analysis, options)   # 실전(default) · 커스텀 · 연습; ValueError → 422
    persona_by_judge = dict((options or {}).get('persona_by_judge') or {})
    for j in active_judges:
        if j.get('persona_id') is not None:
            persona_by_judge.setdefault(j['key'], j['persona_id'])
    previous = list_rounds(project_id, owner)
    round_id = str(uuid.uuid4())
    state = {'kind': 'round', 'round_id': round_id, 'project_id': project_id,
             'round_no': max([item['state'].get('round_no') or 0 for item in previous] or [0]) + 1,
             'status': 'IN_PROGRESS', 'started_at': _now(), 'ended_at': None, 'duration_sec': None,
             'time_limit_sec': TIME_LIMIT_SEC, 'end_reason': None,
             'judges': active_judges, 'evaluation_items': copy.deepcopy(analysis.get('evaluation_items') or []),
             'doc_namespace': analysis.get('doc_namespace'),
             'questions': pooled, 'question_status': {}, 'propagations': [],
             'pipeline': analysis.get('pipeline', 'legacy'), 'agent_followups': {},
             'failure_counts': {}, 'turns': [], 'current_turn_id': None, 'pending_return': None,
             'counts': {'questions': 0, 'followups': 0, 'interruptions': 0},
             'report_progress': 0, 'report_stage': None, 'report_error': None, 'turn_seq': 0, 'seq': 0,
             **({'persona_by_judge': persona_by_judge} if persona_by_judge else {}),
             **({'participant_persona_ids': [j['persona_id'] for j in active_judges if j.get('persona_id') is not None]}
                if participant_judges else {}),
             **mode_state}
    state['questions'] = modes.filter_questions(state['questions'], mode_state)
    modes.remember(round_id, state)
    store.load(round_id, state['questions'])
    turn = _pop_turn(state, store)
    if turn is None:
        store.delete(round_id)
        raise RoundConflict('근거가 있는 질문이 없어 연습을 시작할 수 없습니다.')
    try:
        _insert_round(round_id, project_id, owner, state)
    except Exception:
        store.delete(round_id)
        raise
    # The first question plays the moment the screen opens: synthesize it now, the next two in the background.
    prefetch_audio([modes.turn_speech(round_id, turn)], wait=True)
    _prefetch_queue(round_id)
    _schedule_next_select(round_id, owner, 'start')
    return {'round_id': round_id, 'round_no': state['round_no'], 'time_limit_sec': TIME_LIMIT_SEC,
            'judges': public_judges(judges), 'turn': public_turn(turn), 'mode_info': modes.public_mode(state)}


def _require_active(row: dict | None) -> dict:
    if row is None:
        raise KeyError(NOT_FOUND)
    if row['state']['status'] != 'IN_PROGRESS':
        raise RoundConflict('이미 종료된 회차입니다.')
    return row['state']


def _save_audio(round_id: str, turn_id: str, audio: tuple[str, str, bytes] | None) -> str | None:
    if not audio or not audio[2]:
        return None
    filename, content_type, data = audio
    suffix = Path(filename or '').suffix.lower()
    if suffix not in AUDIO_EXTENSIONS:
        suffix = AUDIO_TYPES.get((content_type or '').split(';')[0].strip().lower(), '.webm')
    directory = audio_root() / round_id
    directory.mkdir(parents=True, exist_ok=True)
    name, index = f'{turn_id}{suffix}', 2
    while (directory / name).exists():
        name, index = f'{turn_id}-{index}{suffix}', index + 1
    (directory / name).write_bytes(data)
    return name


def _pop_after_wait(round_id: str, owner: str | None) -> tuple[dict | None, bool]:
    """The set ran dry while judgments were pending: they may still queue follow-ups, so wait briefly."""
    wait_background(round_id, kinds=('judge',), timeout=END_OF_SET_WAIT_SEC)
    with round_lock(round_id):
        row = get_round(round_id, owner)
        if row is None or row['state']['status'] != 'IN_PROGRESS' or row['state'].get('current_turn_id'):
            return None, True
        state = row['state']
        turn = _pop_turn(state, _sync_store(state))
        _write_state(round_id, owner, state)
        return turn, turn is None


def answer_turn(round_id: str, owner: str | None, *, turn_id: str, transcript: str, duration_sec: float,
                audio: tuple[str, str, bytes] | None = None, live_stt: dict | None = None,
                advance: bool = True) -> dict:
    """live_stt 가 있으면 음성 회차(WS) 답변: 판단은 실시간 전사로 하고, audio(턴 WAV)는 'stt' 작업이 저장 · 최종 전사한다
    (위 voice rounds 설명). 없으면 예전 경로(HTTP 녹음 업로드: 로컬 저장 + 판단 전에 최종 STT)."""
    started = time.perf_counter()
    jobs: list = []
    voice = live_stt is not None
    with round_lock(round_id):
        row = get_round(round_id, owner)
        state = _require_active(row)
        turn = _turn(state, state.get('current_turn_id'))
        if turn is None or turn['id'] != turn_id:
            raise RoundConflict('현재 답변할 차례의 질문이 아닙니다.')
        store = _sync_store(state)
        jobs.extend(_recover_orphan_judgments(state, owner, store))
        audio_file = None if voice else _save_audio(round_id, turn_id, audio)
        part = _record_answer(state, turn, transcript.strip(), duration_sec, audio_file)
        audio_bytes = audio[2] if audio_file else None
        if audio_bytes:
            from . import turn_audio
            wav_ms = turn_audio.wav_duration_ms(audio_bytes)
            if wav_ms is not None:
                part['audio_duration_ms'] = wav_ms
        if audio_file and _final_stt_enabled():
            part['final_stt'] = 'pending'
        if voice:
            stt_job = _prepare_voice_part(round_id, owner, part, turn_id, audio[2] if audio else None, live_stt)
            _join_answer(turn['answer'])
            if stt_job is not None:
                jobs.append(stt_job)
        if turn['kind'] == 'INTERRUPTION':
            original = _turn(state, turn['parent_turn_id'])
            # Enough for the UI to draw the return choice after a reload: who asked the original question.
            state['pending_return'] = {'turn_id': original['id'], 'judge_key': original['judge_key'],
                                       'question_no': original['question_no'], 'interruption_turn_id': turn['id'],
                                       'interruption_judge_key': turn['judge_key']}
            state['current_turn_id'] = None
            if part.get('final_stt') == 'pending' and not voice:
                jobs.append(lambda: _background(round_id, 'stt', _final_stt_job, round_id, owner, turn_id,
                                                part['seq'], audio_bytes))
            _write_state(round_id, owner, state)
            _run_jobs(jobs)
            prefetch_audio([modes.turn_speech(round_id, original)])
            timing = {'total_ms': round((time.perf_counter() - started) * 1000)}
            return {'judgment': None, 'judgment_pending': False, 'turn': None, 'ended': False, 'propagations': [],
                    'counts': counts(state), 'pending_return': state['pending_return'], 'timing': timing,
                    'notices': ['끼어들기 질문에 대한 답변을 기록했습니다. 원래 질문으로 돌아갈지 다음 질문으로 넘어갈지 선택해 주세요.']}
        jobs.append(_schedule_judgment(state, turn, None if voice else part, audio_bytes, allow_followups=advance,
                                       owner=owner, store=store))
        next_turn = _pop_turn(state, store) if advance else None
        if not advance:
            state.update(current_turn_id=None, time_limit_reached=True)
        _write_state(round_id, owner, state)
        _run_jobs(jobs)
    ended = next_turn is None
    if advance:
        if ended:
            next_turn, ended = _pop_after_wait(round_id, owner)
        _prefetch_queue(round_id, 1)
    if not ended:
        _schedule_next_select(round_id, owner, 'answer')
    timing = {'total_ms': round((time.perf_counter() - started) * 1000)}
    logger.info('round %s answer %s: next %s in %sms (judgment async)', round_id, turn_id,
                next_turn and next_turn['kind'], timing['total_ms'])
    return {'judgment': None, 'judgment_pending': True, 'turn': public_turn(next_turn), 'ended': ended,
            'notices': ['답변을 기록했습니다. 판정은 백그라운드에서 진행합니다.'], 'propagations': [],
            'counts': counts(state), 'timing': timing}


def _interruption_schema(candidate_keys: list[str]) -> dict:
    return {'type': 'object', 'additionalProperties': False,
            'required': ['interrupt', 'judge_key', 'question_text', 'reason'],
            'properties': {'interrupt': {'type': 'boolean'},
                           'judge_key': {'type': 'string', 'enum': candidate_keys},
                           'question_text': {'type': 'string'},
                           'reason': {'type': 'string'}}}


def interrupt_check(round_id: str, owner: str | None, *, turn_id: str, partial_transcript: str,
                    elapsed_sec: float, can_interrupt: Callable[[], bool] | None = None) -> dict:
    partial = partial_transcript.strip()
    with round_lock(round_id):
        state = _require_active(get_round(round_id, owner))
        turn = _turn(state, state.get('current_turn_id'))
        if turn is None or turn['id'] != turn_id:
            raise RoundConflict('현재 답변할 차례의 질문이 아닙니다.')
        if turn['kind'] == 'INTERRUPTION' or state.get('pending_return') or turn.get('answer'):
            return {'interrupt': False}
        current = _question(state, turn['question_id'])
        root = thread_root(current)
        used = sum(1 for t in state['turns'] if t['kind'] == 'INTERRUPTION'
                   and thread_root(_question(state, t['question_id'])) == root)
        if used >= MAX_INTERRUPTIONS_PER_QUESTION or elapsed_sec < INTERRUPT_MIN_ELAPSED_SEC or len(partial) < INTERRUPT_MIN_CHARS:
            return {'interrupt': False}
        judges = state['judges']
        asker = turn['judge_key']
        items = {item.get('key'): item.get('name') for item in state.get('evaluation_items', [])}
        candidates = [judge for judge in judges if judge['key'] != asker]
        evidence = evidence4(current.get('evidence_refs'))
        doc_namespace = state.get('doc_namespace')
        question_text = turn['text']
    if not candidates:
        return {'interrupt': False}
    # The model call runs outside the lock so a concurrent answer submission is not blocked; the
    # state is re-validated below before an interruption is recorded.
    evidence = (evidence + [item for item in evidence4(retrieve_evidence(doc_namespace, partial)) if item not in evidence])[:10]
    asker_judge = next((judge for judge in judges if judge['key'] == asker), {'key': asker})
    with log_context(round_id=round_id, turn_id=turn_id, purpose='interruption_check'):
        result = _interruption_call(question_text, asker, asker_judge, candidates, items, partial, elapsed_sec, evidence)
    data = result.data
    return _apply_interruption(round_id, owner, turn_id, root, current, candidates, data, partial, elapsed_sec,
                               can_interrupt=can_interrupt)


def _interruption_call(question_text, asker, asker_judge, candidates, items, partial, elapsed_sec, evidence):
    return configured_gateway().generate_json(
        task='session_updates', schema_name='ptssam_round_interruption',
        schema=_interruption_schema([judge['key'] for judge in candidates]), system_prompt=INTERRUPTION_PROMPT,
        payload={'current_question': question_text,
                 'asker': {'key': asker, 'name': asker_judge.get('name'), 'focus': asker_judge.get('focus')},
                 'candidate_judges': [{'key': judge['key'], 'name': judge.get('name'), 'focus': judge.get('focus'),
                                       'items': [items.get(key) for key in judge.get('item_keys') or [] if items.get(key)],
                                       'persona': str(judge.get('persona_prompt') or '')[:600]} for judge in candidates],
                 'partial_answer_transcript': partial, 'elapsed_sec': round(float(elapsed_sec), 1),
                 'source_evidence': evidence})


def _apply_interruption(round_id, owner, turn_id, root, current, candidates, data, partial, elapsed_sec,
                        *, can_interrupt: Callable[[], bool] | None = None) -> dict:
    keys = {judge['key'] for judge in candidates}
    if not data['interrupt'] or data['judge_key'] not in keys or not data['question_text'].strip():
        return {'interrupt': False}
    with round_lock(round_id):
        if can_interrupt is not None and not can_interrupt():
            return {'interrupt': False}
        row = get_round(round_id, owner)
        if row is None or row['state']['status'] != 'IN_PROGRESS':
            return {'interrupt': False}
        state = row['state']
        turn = _turn(state, state.get('current_turn_id'))
        if (turn is None or turn['id'] != turn_id or turn.get('answer') or state.get('pending_return')
                or any(t['kind'] == 'INTERRUPTION' and thread_root(_question(state, t['question_id'])) == root
                       for t in state['turns'])):
            return {'interrupt': False}
        # Keep what was said so far on the interrupted turn; a "continue" answer is appended to it.
        _record_answer(state, turn, partial, elapsed_sec, None)
        turn['answer']['partial'] = True
        interruption = _add_turn(state, kind='INTERRUPTION', question=current, text=data['question_text'].strip(),
                                 judge_key=data['judge_key'], parent_turn_id=turn['id'], reason=data['reason'].strip())
        _write_state(round_id, owner, state)
    return {'interrupt': True, 'turn': {'turn_id': interruption['id'], 'kind': 'INTERRUPTION',
                                        'judge_key': interruption['judge_key'], 'text': interruption['text'],
                                        'reason': interruption['interrupt_reason']}}


def return_after_interruption(round_id: str, owner: str | None, choice: str, *, advance: bool = True) -> dict:
    with round_lock(round_id):
        state = _require_active(get_round(round_id, owner))
        pending = state.get('pending_return')
        if not pending:
            raise RoundConflict('돌아갈 질문이 없습니다.')
        original = _turn(state, pending['turn_id'])
        state['pending_return'] = None
        if choice == 'continue':
            state['current_turn_id'] = original['id']
            _write_state(round_id, owner, state)
            return {'judgment': None, 'turn': public_turn(original), 'ended': False, 'propagations': [],
                    'counts': counts(state), 'notices': ['원래 질문에 이어서 답변해 주세요. 앞서 말한 내용에 이어 붙여 기록합니다.']}
        # "next": judge what was said before the interruption, without generating follow-ups for it.
        if original.get('answer'):
            original['answer']['partial'] = False
        # "next": the partial answer is judged asynchronously (no follow-ups); the next question comes right away.
        store = _sync_store(state)
        jobs = _recover_orphan_judgments(state, owner, store) + [_schedule_judgment(state, original, None, None, allow_followups=False, owner=owner, store=store)]
        next_turn = _pop_turn(state, store) if advance else None
        if not advance:
            state.update(current_turn_id=None, time_limit_reached=True)
        _write_state(round_id, owner, state)
        _run_jobs(jobs)
    ended = next_turn is None
    if advance:
        if ended:
            next_turn, ended = _pop_after_wait(round_id, owner)
        _prefetch_queue(round_id, 1)
    if not ended:
        _schedule_next_select(round_id, owner, 'return')
    return {'judgment': None, 'judgment_pending': True, 'turn': public_turn(next_turn), 'ended': ended,
            'notices': ['다음 질문으로 넘어갑니다. 앞선 답변은 백그라운드에서 판정합니다.'], 'propagations': [],
            'counts': counts(state)}


def discard_unasked_turn(round_id: str, owner: str | None, turn_id: str, *, restore_interrupted: bool = False) -> bool:
    """음성 합성 중 마감된 질문을 회차에서 제외한다. 아직 답변 중이면 끼어들기 전 질문으로 복구한다."""
    with round_lock(round_id):
        state = _require_active(get_round(round_id, owner))
        turn = _turn(state, state.get('current_turn_id'))
        if turn is None or turn['id'] != turn_id or turn.get('answer'):
            return False
        state['turns'].remove(turn)
        state['counts'] = counts(state)
        if restore_interrupted:
            original = _turn(state, turn['parent_turn_id'])
            original['answer'] = None
            state['current_turn_id'] = original['id']
        else:
            state.update(current_turn_id=None, time_limit_reached=True)
        _write_state(round_id, owner, state)
        return True


def _spawn(target: Callable[..., Any], *args) -> None:
    context = contextvars.copy_context()
    threading.Thread(target=context.run, args=(target, *args), daemon=True, name='round-report').start()


def turn_answered(turn: dict) -> bool:
    """A turn counts as answered if any answer part has text or a recording (an interrupted partial counts)."""
    return any(part['transcript'].strip() or part.get('audio_file') or part.get('audio')
               for part in (turn.get('answer') or {}).get('parts', []))


def answered_count(state: dict) -> int:
    return sum(1 for turn in state['turns'] if turn['kind'] in ASKED_KINDS and turn_answered(turn))


def pause_round(round_id: str, owner: str | None, *, elapsed_sec: float) -> None:
    """일시정지 시점의 누적 진행 시간(초)을 라운드 상태에 기록해 종료 시 정지 시간이 합산되지 않게 한다."""
    with round_lock(round_id):
        state = _require_active(get_round(round_id, owner))
        state['accumulated_elapsed_sec'] = round(max(0.0, float(elapsed_sec or 0.0)), 1)
        state['paused_at'] = _now()
        state['resumed_at'] = None
        _write_state(round_id, owner, state)


def resume_round(round_id: str, owner: str | None, *, elapsed_sec: float | None = None) -> dict:
    """이어하기 시점의 누적 진행 시간(초)과 재개 시각을 라운드 상태에 기록한다."""
    with round_lock(round_id):
        state = _require_active(get_round(round_id, owner))
        if elapsed_sec is not None:
            state['accumulated_elapsed_sec'] = round(max(0.0, float(elapsed_sec)), 1)
        state['paused_at'] = None
        state['resumed_at'] = _now()
        _write_state(round_id, owner, state)
        return state


def _require_saved_answer_boundary(state: dict) -> None:
    turns = state.get('turns') or []
    if ('current_turn_id' not in state or state['current_turn_id'] is not None or state.get('pending_return')
            or not turns or not (turns[-1].get('answer') or {}).get('parts') or not answered_count(state)):
        raise RoundConflict('답변 저장 후 질문 전환 상태를 확인할 수 없습니다.')


def recover_between_turns(round_id: str, owner: str | None) -> dict:
    """판정이 추가할 꼬리질문까지 반영한 뒤 기존 선택기로 다음 턴을 복원한다."""
    with round_lock(round_id):
        state = _require_active(get_round(round_id, owner))
        _require_saved_answer_boundary(state)
        _run_jobs(_recover_orphan_judgments(state, owner, _sync_store(state)))
    if not wait_background(round_id, kinds=('judge',), timeout=END_OF_SET_WAIT_SEC):
        raise RoundConflict('답변 판정이 진행 중입니다.')
    with round_lock(round_id):
        state = _require_active(get_round(round_id, owner))
        if state.get('current_turn_id'):
            return state
        _require_saved_answer_boundary(state)
        store = _sync_store(state)
        if store.pending_jobs(round_id) or any(t.get('judgment_status') == 'pending' for t in state['turns']):
            raise RoundConflict('답변 판정이 완료되지 않았습니다.')
        if _pop_turn(state, store) is not None:
            _write_state(round_id, owner, state)
        return state


def _active_elapsed_sec(state: dict, ended: datetime) -> float:
    """일시정지·이탈 시간을 제외한 실제 진행 시간(초)을 계산한다."""
    if state.get('paused_at'):
        return max(0.0, float(state.get('accumulated_elapsed_sec') or 0.0))
    if state.get('resumed_at'):
        base = max(0.0, float(state.get('accumulated_elapsed_sec') or 0.0))
        resumed = datetime.fromisoformat(state['resumed_at'])
        return base + max(0.0, (ended - resumed).total_seconds())
    return max(0.0, (ended - datetime.fromisoformat(state['started_at'])).total_seconds())


def end_round(round_id: str, owner: str | None, *, duration_sec: float | None, reason: str,
              report_runner: Callable[[str, str | None], None] | None = None, verify_exhaustion: bool = False) -> dict:
    with round_lock(round_id):
        row = get_round(round_id, owner)
        if row is None:
            raise KeyError(NOT_FOUND)
        state = row['state']
        start_job = False
        if state['status'] == 'IN_PROGRESS':
            if verify_exhaustion:
                _require_saved_answer_boundary(state)
                store = _sync_store(state)
                asked = _asked_ids(state)
                statuses = state.get('question_status', {})
                failures = state.get('failure_counts', {})
                persisted_pending = any(
                    q['id'] not in asked and q.get('queue_score') is not None
                    and statuses.get(q['id'], PENDING) == PENDING and failures.get(q['criterion_key'], 0) < MAX_FAILURES
                    for q in state['questions'])
                if (persisted_pending or store.peek(round_id, 1) or store.pending_jobs(round_id)
                        or any(t.get('judgment_status') == 'pending' for t in state['turns'])):
                    raise RoundConflict('잔여 질문 또는 진행 중인 판정이 있습니다.')
            answered = bool(answered_count(state))
            if not answered and reason != 'timeout':
                # Nothing to evaluate: keep the round open (the user may continue or delete it).
                raise RoundConflict('아직 답변한 질문이 없어 평가 보고서를 만들 수 없습니다. 질문에 한 번 이상 답변한 뒤 끝내 주세요.')
            ended = datetime.now(timezone.utc)
            elapsed = _active_elapsed_sec(state, ended)
            state.update({'ended_at': ended.isoformat(timespec='seconds'), 'end_reason': reason,
                          'duration_sec': round(max(0.0, float(duration_sec if duration_sec is not None else elapsed)), 1),
                          'paused_at': None, 'current_turn_id': None, 'pending_return': None})
            start_job = answered
            if not start_job:
                state['status'] = 'ENDED'
        elif not verify_exhaustion and state['status'] in ('ENDED', 'REPORT_FAILED'):
            start_job = bool(answered_count(state))  # retry a failed or never-started report
        jobs: list = []
        if start_job:
            state.update({'status': 'REPORTING', 'report_progress': 0, 'report_stage': REPORT_STAGES[0],
                          'report_error': None, 'report_started_at': _now()})
            try:   # judgments lost to a restart are re-run so the report (which waits for them) is complete
                jobs = _recover_orphan_judgments(state, owner, _sync_store(state))
            except QuestionStoreUnavailable:
                logger.warning('question store unavailable at end of round %s; skipping judgment recovery', round_id)
        _write_state(round_id, owner, state)
        _run_jobs(jobs)
        summary = {**counts(state), 'duration_sec': state['duration_sec']}
    if start_job:
        from .round_reports import run_report_job
        _spawn(report_runner or run_report_job, round_id, owner)
    return {'summary': summary}


def _eta(state: dict) -> int | None:
    if state.get('status') != 'REPORTING':
        return None
    progress = state.get('report_progress') or 0
    try:
        elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(state['report_started_at'])).total_seconds()
    except (KeyError, TypeError, ValueError):
        return None
    if progress <= 5:
        return 120
    return max(1, round(elapsed * (100 - progress) / progress))


def round_snapshot(round_id: str, owner: str | None) -> dict:
    row = get_round(round_id, owner)
    if row is None:
        raise KeyError(NOT_FOUND)
    state = row['state']
    turns = [{key: turn.get(key) for key in ('id', 'kind', 'question_id', 'judge_key', 'text', 'parent_turn_id',
                                             'interrupt_reason', 'question_no', 'asked_at', 'judgment',
                                             'judgment_status', 'question_update')}
             | {'answer': ({key: turn['answer'].get(key) for key in ('transcript', 'duration_sec', 'audio_file', 'partial',
                                                                   'raw_transcript', 'stt_corrections')
                            if key in turn['answer'] or key in ('transcript', 'duration_sec', 'audio_file', 'partial')}
                           if turn.get('answer') else None)}
             for turn in state['turns']]
    return {'round_id': round_id, 'project_id': row['project_id'], 'round_no': state['round_no'],
            'status': state['status'], 'started_at': state['started_at'], 'ended_at': state['ended_at'],
            'duration_sec': state['duration_sec'], 'time_limit_sec': state['time_limit_sec'],
            'end_reason': state['end_reason'], 'judges': public_judges(state['judges']),
            # `turn` = the turn to resume (same shape as start/answer responses); `current_turn` kept as an alias.
            'turns': turns, 'turn': public_turn(_turn(state, state.get('current_turn_id'))),
            'current_turn': public_turn(_turn(state, state.get('current_turn_id'))),
            'current_turn_id': state.get('current_turn_id'),
            'pipeline': state.get('pipeline', 'legacy'), 'priority_updates': state.get('priority_updates', [])[-20:],
            'pending_return': state.get('pending_return'), 'counts': counts(state),
            'question_count': len(state['questions']), 'question_status': state.get('question_status', {}),
            'propagations': state.get('propagations', []), 'failure_counts': state.get('failure_counts', {}),
            'pending_judgments': sum(1 for t in state['turns'] if t.get('judgment_status') == 'pending'),
            'report_progress': state.get('report_progress', 0), 'report_stage': state.get('report_stage'),
            'report_error': state.get('report_error'), 'eta_sec': _eta(state), 'mode_info': modes.public_mode(state)}


def purge_project_question_sets(project_id: str) -> None:
    """Drop the live question sets of every round of a proposal (call before/after proposal deletion)."""
    ids = [row['id'] for row in lab_store._sessions(project_id)]
    store = _store()
    for round_id in ids:
        try:
            store.delete(round_id)
        except QuestionStoreUnavailable:
            logger.warning('could not delete the live question set of round %s (it expires by TTL)', round_id)


def delete_round(round_id: str, owner: str | None) -> None:
    with round_lock(round_id):
        if get_round(round_id, owner) is None:
            raise KeyError(NOT_FOUND)
        lab_store.REPORTS.delete(lab_store.key(round_id))
        lab_store.SESSIONS.delete(lab_store.key(round_id))
    try:
        _store().delete(round_id)
    except QuestionStoreUnavailable:
        logger.warning('could not delete the live question set of round %s (it expires by TTL)', round_id)
    from .proposals import delete_round_vectors  # lazy: proposals imports round modules
    delete_round_vectors(round_id)               # follow-up vectors q:<round_id> (never raises)
    from . import turn_audio
    turn_audio.delete_round(round_id)            # S3 턴 음성(never raises)
    directory = audio_root() / round_id
    if directory.is_dir():
        shutil.rmtree(directory, ignore_errors=True)   # 녹음 파일 + turn-audio/(로컬 턴 음성)


def audio_path(round_id: str, owner: str | None, turn_id: str) -> Path | None:
    row = get_round(round_id, owner)
    if row is None:
        return None
    turn = _turn(row['state'], turn_id)
    name = ((turn or {}).get('answer') or {}).get('audio_file')
    if not name or '/' in name or '\\' in name or name.startswith('.'):
        return None
    path = audio_root() / round_id / name
    return path if path.is_file() else None


# ---------------------------------------------------------------- HTTP layer

class InterruptBody(BaseModel):
    turn_id: str = Field(min_length=1, max_length=32)
    partial_transcript: str = Field(default='', max_length=30000)
    elapsed_sec: float = Field(default=0, ge=0, le=86400)


class ReturnBody(BaseModel):
    choice: Literal['continue', 'next']


class EndBody(BaseModel):
    duration_sec: float | None = Field(default=None, ge=0, le=86400)
    reason: Literal['user', 'timeout', 'completed'] = 'user'


async def _call(fn: Callable[..., Any], *args, **kwargs):
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except KeyError as exc:
        message = exc.args[0] if exc.args and isinstance(exc.args[0], str) and ' ' in exc.args[0] else NOT_FOUND
        return JSONResponse({'error': message}, status_code=404)
    except RoundConflict as exc:
        return JSONResponse({'error': str(exc)}, status_code=409)
    except (GatewayConfigurationError, QuestionStoreUnavailable) as exc:
        return JSONResponse({'error': str(exc)}, status_code=503)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
    except Exception as exc:
        logger.exception('round request failed')
        return JSONResponse({'error': f'AI 처리에 실패했습니다. 잠시 후 다시 시도해 주세요. ({type(exc).__name__})'},
                            status_code=502)


class RoundOptions(BaseModel):
    """Optional start options; an empty body (or none) is 실전 모드, exactly as before."""
    mode: Literal['real', 'custom', 'practice'] | None = None
    personas: dict[str, dict[str, str | None] | None] | None = None   # custom: {J1: {gender, seniority, ...}}
    section_key: str | None = Field(None, max_length=64)            # practice: evaluation item key
    judge_keys: list[str] | None = Field(None, max_length=20)        # practice: 일부 위원만(고른 위원의 질문만)


@router.post('/api/proposals/{project_id}/rounds')
async def create_round(project_id: str, body: RoundOptions | None = None):
    options = body.model_dump(exclude_none=True) if body is not None else None
    return await _call(start_round, project_id, _owner(), options)


@router.post('/api/rounds/{round_id}/answer')
async def answer(round_id: str, turn_id: str = Form(..., min_length=1, max_length=32),
                 transcript: str = Form('', max_length=30000), duration_sec: float = Form(0, ge=0, le=86400),
                 audio: UploadFile | None = File(None)):
    payload = None
    if audio is not None:
        data = await audio.read(MAX_AUDIO_BYTES + 1)
        if len(data) > MAX_AUDIO_BYTES:
            return JSONResponse({'error': '녹음 파일은 50MB를 넘을 수 없습니다.'}, status_code=413)
        payload = (audio.filename or '', audio.content_type or '', data)
        # Final local re-transcription runs in the background (answer_turn); judgment uses the live transcript.
    return await _call(answer_turn, round_id, _owner(), turn_id=turn_id, transcript=transcript,
                       duration_sec=duration_sec, audio=payload)


def _final_transcript(audio_bytes: bytes, hotwords: list[str] | None = None) -> str:
    """Re-transcribe the submitted answer with an accurate local model.

    The browser's live transcript comes from the fast streaming model (zipformer-ko), which drops much
    of a longer Korean answer; scoring needs the full text. Local model only (no audio leaves the host).
    Runs in a background job after the answer is judged; its text replaces the stored transcript (the live one
    is kept as `live_transcript`). Returns '' on failure (live transcript kept). PTSSAM_FINAL_STT_MODEL=off disables.
    `hotwords`: 제안 용어 사전 상위 용어(faster-whisper 힌트). 교정은 호출한 쪽(_dictionary_transcript)이 한다.
    """
    model = _final_stt_model()
    if not audio_bytes or model in ('', 'off'):
        return ''
    try:
        from ..web_demo import _local_transcribe
        if hotwords:
            return _local_transcribe(model, audio_bytes, 'ko', hotwords=hotwords).strip()
        return _local_transcribe(model, audio_bytes, 'ko').strip()
    except Exception:
        logger.exception('final answer transcription failed; using the live transcript')
        return ''


@router.post('/api/rounds/{round_id}/interrupt-check')
async def interrupt(round_id: str, body: InterruptBody):
    return await _call(interrupt_check, round_id, _owner(), turn_id=body.turn_id,
                       partial_transcript=body.partial_transcript, elapsed_sec=body.elapsed_sec)


@router.post('/api/rounds/{round_id}/return')
async def return_choice(round_id: str, body: ReturnBody):
    return await _call(return_after_interruption, round_id, _owner(), body.choice)


@router.post('/api/rounds/{round_id}/end')
async def end(round_id: str, body: EndBody | None = None):
    body = body or EndBody()
    return await _call(end_round, round_id, _owner(), duration_sec=body.duration_sec, reason=body.reason)


@router.get('/api/rounds/{round_id}')
async def snapshot(round_id: str):
    return await _call(round_snapshot, round_id, _owner())


def _report_response(round_id: str, owner: str | None):
    row = get_round(round_id, owner)
    if row is None:
        raise KeyError(NOT_FOUND)
    state = row['state']
    if state['status'] == 'REPORTED':
        from .round_reports import normalize_report  # lazy: round_reports imports this module
        report = normalize_report(get_report(round_id))
        if report is not None:
            from .round_aggregates import judge_results  # lazy: round_aggregates imports this module
            # 11.18 시안 회차 보고서(PDF): 심사위원별 결과와 회차 모드
            report = {**report, 'mode': state.get('mode') or modes.DEFAULT_MODE,
                      'judge_results': judge_results(state, report)}
            if (state.get('mode') or modes.DEFAULT_MODE) != modes.DEFAULT_MODE:
                return {**report, 'mode_info': modes.public_mode(state)}         # which mode/personas this round used
            return report
    if state['status'] in ('ENDED', 'REPORTING'):
        return JSONResponse({'progress': state.get('report_progress', 0), 'stage': state.get('report_stage'),
                             'eta_sec': _eta(state)}, status_code=202)
    if state['status'] == 'REPORT_FAILED':
        return JSONResponse({'error': '보고서 생성에 실패했습니다. 회차 종료를 다시 요청하면 재시도합니다.',
                             'status': 'REPORT_FAILED', 'detail': state.get('report_error')}, status_code=409)
    return JSONResponse({'error': '아직 진행 중인 회차입니다.', 'status': state['status']}, status_code=409)


@router.get('/api/rounds/{round_id}/report')
async def report(round_id: str):
    return await _call(_report_response, round_id, _owner())


@router.get('/api/rounds/{round_id}/turns/{turn_id}/audio')
async def turn_audio(round_id: str, turn_id: str):
    path = await asyncio.to_thread(audio_path, round_id, _owner(), turn_id)
    if path is None:
        return JSONResponse({'error': '녹음 파일을 찾을 수 없습니다.'}, status_code=404)
    media = {'.webm': 'audio/webm', '.ogg': 'audio/ogg', '.oga': 'audio/ogg', '.wav': 'audio/wav', '.mp3': 'audio/mpeg',
             '.m4a': 'audio/mp4', '.mp4': 'audio/mp4', '.aac': 'audio/aac', '.flac': 'audio/flac'}
    return FileResponse(path, media_type=media.get(path.suffix, 'application/octet-stream'))


@router.delete('/api/rounds/{round_id}')
async def remove(round_id: str):
    result = await _call(delete_round, round_id, _owner())
    return result if isinstance(result, JSONResponse) else {'deleted': True}
