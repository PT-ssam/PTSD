"""AI-call and application logs for the admin console (관리자 > AI 로그 / 시스템 로그).

Usage
-----
Tag AI calls with what they are for; the gateway (bedrock_gateway.generate_json) and the
embedding provider record every call with the tags active at call time::

    from .ai_log import log_context
    with log_context(round_id=rid, turn_id=tid, purpose='answer_judgment'):
        workflow.judge_answer(...)

Tags nest (inner values win). ``user_id`` defaults to the logged-in user (lab_auth.current_user).
contextvars do NOT flow into ``threading.Thread`` / ``ThreadPoolExecutor`` by themselves — submit
through ``bind(fn)`` (or ``contextvars.copy_context().run``) so worker calls keep the tags::

    pool.submit(bind(generate), job)

Application logs: ``install_log_handler()`` (called once at app startup) stores WARNING+ from every
logger and INFO+ from ``ptssam.*`` loggers in ``lab_app_logs``.

Sink (PTSSAM_LOG_SINK): sqlite(기본, 관리자 화면용) | stdout(운영: 한 줄 JSON 로그 → Loki, 프롬프트·응답 본문은 넣지 않음) | off.
Storage (sqlite): tables (lab_ai_logs, lab_app_logs, lab_flow_steps) live in the lab SQLite DB. Full request/response JSON is kept (admin-only data);
any single text field over ~200KB is truncated. Rows older than 30 days or beyond the newest 50,000
per table are pruned periodically. Logging never raises into the caller.
"""
from __future__ import annotations

import contextvars
import json
import logging
import sys
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

from . import lab_store

MAX_TEXT_CHARS = 200_000
RETENTION_DAYS = 30
MAX_ROWS = 50_000
PRUNE_EVERY = 500          # inserts between prunes (per process)
PRUNE_INTERVAL_SEC = 600   # ...or at least this often
CONTEXT_FIELDS = ('user_id', 'project_id', 'round_id', 'turn_id', 'purpose')

_context: contextvars.ContextVar[dict] = contextvars.ContextVar('ptssam_log_context', default={})
_schema_ready: set[str] = set()
_schema_lock = threading.Lock()
_prune_state = {'count': 0, 'at': 0.0}
_prune_lock = threading.Lock()
_guard = threading.local()


# ---------------------------------------------------------------------------- context

@contextmanager
def log_context(**fields: Any) -> Iterator[None]:
    """Tag AI/app logs written inside this block (None values are ignored)."""
    token = _context.set({**_context.get(), **{k: v for k, v in fields.items() if v is not None}})
    try:
        yield
    finally:
        _context.reset(token)


def set_log_fields(**fields: Any) -> None:
    """Update tags in place. Only use inside an enclosing log_context() block, whose exit restores the
    previous tags (ContextVar.reset), e.g. to switch ``purpose`` per stage of a long job."""
    _context.set({**_context.get(), **{k: v for k, v in fields.items() if v is not None}})


def current_log_context() -> dict:
    context = dict(_context.get())
    if 'user_id' not in context:
        try:
            from .lab_auth import current_user
            user = current_user.get()
            if user:
                context['user_id'] = user
        except Exception:
            pass
    return context


def bind(fn: Callable) -> Callable:
    """Wrap fn so it runs with a copy of the caller's contextvars (log tags, current user) in any thread."""
    context = contextvars.copy_context()

    def run(*args, **kwargs):
        return context.copy().run(fn, *args, **kwargs)
    return run


# ---------------------------------------------------------------------------- storage

def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _db_key() -> str:
    import os
    return os.environ.get('PTSSAM_LAB_DB_PATH', '~/.local/share/ptssam/ai-lab.sqlite3')


def _writes_allowed() -> bool:
    """Test runs must never log into the real app DB: under unittest/pytest, write only when the test
    pointed PTSSAM_LAB_DB_PATH at its own (temp) DB. Some existing tests clear os.environ entirely."""
    import os
    if os.environ.get('PTSSAM_LAB_DB_PATH', '').strip():
        return True
    runner = ' '.join(sys.argv[:1]).lower()
    return not ('unittest' in runner or 'pytest' in runner or 'pytest' in sys.modules)


def sink() -> str:
    import os
    value = os.environ.get('PTSSAM_LOG_SINK', 'sqlite').strip().lower()
    return value if value in ('sqlite', 'stdout', 'off') else 'sqlite'


def emit_json(logger_name: str, record: dict) -> None:
    """stdout 싱크: 값이 있는 칸만 한 줄 JSON 으로."""
    logging.getLogger(logger_name).info(json.dumps({k: v for k, v in record.items() if v not in (None, '')},
                                                   ensure_ascii=False, default=str))


def connect():
    """lab DB connection with the log tables present (idempotent, checked once per DB path)."""
    db = lab_store._connect()
    key = _db_key()
    if key not in _schema_ready:
        with _schema_lock:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS lab_ai_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, task TEXT, model TEXT,
                    schema_name TEXT, prompt_version TEXT, status TEXT NOT NULL CHECK (status IN ('OK','ERROR')),
                    error TEXT, latency_ms INTEGER, retry_count INTEGER, input_tokens INTEGER, output_tokens INTEGER,
                    reasoning_effort TEXT, user_id TEXT, project_id TEXT, round_id TEXT, turn_id TEXT, purpose TEXT,
                    system_prompt TEXT, request_json TEXT, response_json TEXT);
                CREATE INDEX IF NOT EXISTS lab_ai_logs_created ON lab_ai_logs(created_at);
                CREATE INDEX IF NOT EXISTS lab_ai_logs_task ON lab_ai_logs(task, id);
                CREATE INDEX IF NOT EXISTS lab_ai_logs_project ON lab_ai_logs(project_id, id);
                CREATE INDEX IF NOT EXISTS lab_ai_logs_round ON lab_ai_logs(round_id, id);
                CREATE TABLE IF NOT EXISTS lab_app_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, level TEXT NOT NULL,
                    levelno INTEGER NOT NULL, logger TEXT, message TEXT, exc_text TEXT,
                    user_id TEXT, project_id TEXT, round_id TEXT);
                CREATE INDEX IF NOT EXISTS lab_app_logs_created ON lab_app_logs(created_at);
                CREATE INDEX IF NOT EXISTS lab_app_logs_level ON lab_app_logs(levelno, id);
                CREATE TABLE IF NOT EXISTS lab_flow_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
                    flow TEXT NOT NULL, kind TEXT NOT NULL, step TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('OK','ERROR')), latency_ms INTEGER,
                    input_json TEXT, output_json TEXT, error TEXT,
                    user_id TEXT, project_id TEXT, round_id TEXT, turn_id TEXT);
                CREATE INDEX IF NOT EXISTS lab_flow_steps_created ON lab_flow_steps(created_at);
                CREATE INDEX IF NOT EXISTS lab_flow_steps_project ON lab_flow_steps(project_id, id);
                CREATE INDEX IF NOT EXISTS lab_flow_steps_round ON lab_flow_steps(round_id, id);
                CREATE INDEX IF NOT EXISTS lab_flow_steps_voice ON lab_flow_steps(flow, user_id, created_at);
            ''')
            _schema_ready.add(key)
    return db


def _clip(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            value = repr(value)
    if len(value) > MAX_TEXT_CHARS:
        value = value[:MAX_TEXT_CHARS] + f'\n…[truncated {len(value) - MAX_TEXT_CHARS} chars]'
    return value


def _maybe_prune(db) -> None:
    with _prune_lock:
        _prune_state['count'] += 1
        due = _prune_state['count'] >= PRUNE_EVERY or time.monotonic() - _prune_state['at'] > PRUNE_INTERVAL_SEC
        if not due:
            return
        _prune_state.update(count=0, at=time.monotonic())
    cutoff = (datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).strftime('%Y-%m-%dT%H:%M:%S')
    for table in ('lab_ai_logs', 'lab_app_logs', 'lab_flow_steps'):
        db.execute(f'DELETE FROM {table} WHERE created_at < ?', (cutoff,))
        db.execute(f'DELETE FROM {table} WHERE id <= (SELECT id FROM {table} ORDER BY id DESC LIMIT 1 OFFSET ?)',
                   (MAX_ROWS,))


def _report_failure(what: str) -> None:
    # Never through logging (would recurse into the DB handler).
    try:
        exc = sys.exc_info()[1]
        print(f'[ai_log] could not write {what}: {type(exc).__name__}: {exc}', file=sys.stderr)
    except Exception:
        pass


def record_ai_call(*, task: str | None, model: str | None, status: str, latency_ms: int | None = None,
                   schema_name: str | None = None, error: str | None = None, retry_count: int | None = None,
                   input_tokens: int | None = None, output_tokens: int | None = None,
                   reasoning_effort: str | None = None, system_prompt: str | None = None,
                   request: Any = None, response: Any = None, prompt_version: str | None = None,
                   **context: Any) -> None:
    """Insert one lab_ai_logs row. Context tags come from log_context() unless passed explicitly."""
    mode = sink()
    if mode == 'off':
        return
    if mode == 'stdout':
        try:
            tags = {**current_log_context(), **{k: v for k, v in context.items() if v is not None}}
            emit_json('ptssam.ai_call', {
                'task': task, 'model': model, 'schema': schema_name, 'status': 'OK' if status == 'OK' else 'ERROR',
                'latency_ms': latency_ms, 'retries': retry_count, 'input_tokens': input_tokens,
                'output_tokens': output_tokens, 'effort': reasoning_effort, 'error': (error or '')[:500] or None,
                **{name: tags.get(name) for name in CONTEXT_FIELDS}})
        except Exception:
            _report_failure('AI log')
        return
    if getattr(_guard, 'busy', False) or not _writes_allowed():
        return
    _guard.busy = True
    try:
        if prompt_version is None:
            try:
                from .prompts import PROMPT_VERSION
                prompt_version = PROMPT_VERSION
            except Exception:
                prompt_version = None
        tags = {**current_log_context(), **{k: v for k, v in context.items() if v is not None}}
        with closing(connect()) as db, db:
            db.execute('''INSERT INTO lab_ai_logs(created_at,task,model,schema_name,prompt_version,status,error,latency_ms,
                retry_count,input_tokens,output_tokens,reasoning_effort,user_id,project_id,round_id,turn_id,purpose,
                system_prompt,request_json,response_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (_now(), task, model, schema_name, prompt_version, 'OK' if status == 'OK' else 'ERROR', _clip(error),
                 latency_ms, retry_count, input_tokens, output_tokens, reasoning_effort or None,
                 *(str(tags[name]) if tags.get(name) is not None else None for name in CONTEXT_FIELDS),
                 _clip(system_prompt), _clip(request), _clip(response)))
            _maybe_prune(db)
    except Exception:
        _report_failure('AI log')
    finally:
        _guard.busy = False


def usage_tokens(response: Any) -> tuple[int | None, int | None, dict | None]:
    """(input, output, raw usage dict) from an OpenAI-compatible response; Nones when absent."""
    usage = getattr(response, 'usage', None)
    if usage is None:
        return None, None, None
    try:
        raw = usage.model_dump() if hasattr(usage, 'model_dump') else dict(usage)
    except Exception:
        raw = None
    return getattr(usage, 'prompt_tokens', None), getattr(usage, 'completion_tokens', None), raw


# ---------------------------------------------------------------------------- app log handler

class DBLogHandler(logging.Handler):
    """WARNING+ from any logger, INFO+ from ptssam.*, into lab_app_logs. Never raises or recurses."""

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(_guard, 'busy', False) or record.name.startswith('ptssam.ai_log') or not _writes_allowed():
            return
        if record.levelno < logging.WARNING and not (record.name.startswith('ptssam') and record.levelno >= logging.INFO):
            return
        _guard.busy = True
        try:
            try:
                message = record.getMessage()
            except Exception:
                message = str(record.msg)
            exc_text = None
            if record.exc_info:
                exc_text = logging.Formatter().formatException(record.exc_info)
            elif record.exc_text:
                exc_text = record.exc_text
            tags = current_log_context()
            with closing(connect()) as db, db:
                db.execute('''INSERT INTO lab_app_logs(created_at,level,levelno,logger,message,exc_text,user_id,project_id,round_id)
                              VALUES (?,?,?,?,?,?,?,?,?)''',
                           (_now(), record.levelname, record.levelno, record.name, _clip(message), _clip(exc_text),
                            tags.get('user_id'), tags.get('project_id'), tags.get('round_id')))
                _maybe_prune(db)
        except Exception:
            _report_failure('app log')
        finally:
            _guard.busy = False


_handler: DBLogHandler | None = None


def install_log_handler() -> DBLogHandler:
    """Attach the DB handler to the root and uvicorn loggers once (call after uvicorn configured logging)."""
    global _handler
    if _handler is None:
        _handler = DBLogHandler(level=logging.INFO)
    ptssam = logging.getLogger('ptssam')
    if ptssam.level == logging.NOTSET or ptssam.level > logging.INFO:
        ptssam.setLevel(logging.INFO)
    # uvicorn loggers don't propagate to root; attach there too so server errors are captured.
    for name in ('', 'uvicorn'):
        target = logging.getLogger(name)
        if _handler not in target.handlers:
            target.addHandler(_handler)
    return _handler
