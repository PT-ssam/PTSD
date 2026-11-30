"""Service-admin API for the AI lab (요구사항 FR-01 / 사내 관리자: 계정·권한·공통 코드 관리).

Every route lives under /api/admin/, which auth_middleware restricts to role ADMIN.
CLI (test accounts): uv run --no-sync python -m src.ai_eval.lab_admin create-user --email a@b.c --role ADMIN
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import sqlite3
import uuid
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import lab_store
from .lab_auth import ROLES, _db, _password, current_user

router = APIRouter(prefix='/api/admin')
PERSONAS_PATH = Path(__file__).resolve().parents[3] / 'docs' / 'judge-personas-v1.json'
ROLE_LABELS = {'USER': '사용자', 'REVIEWER': '운영진', 'ADMIN': '서비스 관리자'}


class NewUser(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(min_length=3, max_length=255)
    role: str = 'USER'
    password: str | None = Field(default=None, min_length=12, max_length=256)


class UserPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: str | None = None
    is_active: bool | None = None


def _temp_password() -> str:
    return secrets.token_urlsafe(12)  # 16 chars, satisfies the 12-char login minimum


def _valid_email(email: str) -> bool:
    parts = email.split('@')
    return len(parts) == 2 and all(parts)


def create_user(email: str, role: str = 'USER', password: str | None = None) -> tuple[dict, str | None]:
    """Returns (user, generated_password). generated_password is None when a password was supplied."""
    email = email.strip().lower()
    if not _valid_email(email):
        raise ValueError('이메일을 확인해 주세요.')
    if role not in ROLES:
        raise ValueError('역할은 USER, REVIEWER, ADMIN 중 하나여야 합니다.')
    generated = None if password else _temp_password()
    user = {'id': str(uuid.uuid4()), 'email': email, 'role': role}
    try:
        with _db() as db:
            db.execute('INSERT INTO lab_users(id,email,password_hash,role) VALUES(?,?,?,?)',
                       (user['id'], email, _password(password or generated, secrets.token_bytes(16)), role))
    except sqlite3.IntegrityError as exc:
        raise ValueError('이미 등록된 이메일입니다.') from exc
    return user, generated


def _active_admins(db) -> int:
    return db.execute("SELECT COUNT(*) FROM lab_users WHERE role='ADMIN' AND is_active=1").fetchone()[0]


def _session_counts(state_json: str) -> dict:
    try:
        state = json.loads(state_json)
    except ValueError:
        return {'question_count': 0, 'answered_count': 0, 'ended': False}
    return {'question_count': len(state.get('questions', [])), 'answered_count': len(state.get('history', [])),
            'ended': bool(state.get('ended'))}


@router.get('/overview')
def overview():
    with _db() as db:
        lab_store.attach_core_snapshot(db)   # 제안·회차·보고서는 ai_records 에 있다(PTSD-254)
        roles = {row['role']: row['n'] for row in db.execute(
            'SELECT role, COUNT(*) n FROM lab_users WHERE is_active=1 GROUP BY role')}
        inactive = db.execute('SELECT COUNT(*) FROM lab_users WHERE is_active=0').fetchone()[0]
        projects = db.execute('SELECT COUNT(*) FROM lab_projects WHERE deleted_at IS NULL').fetchone()[0]
        sessions = db.execute('SELECT COUNT(*) FROM lab_sessions').fetchone()[0]
        week = db.execute("SELECT COUNT(*) FROM lab_sessions WHERE created_at >= datetime('now','-7 days')").fetchone()[0]
        reports = db.execute('SELECT COUNT(*) FROM lab_reports').fetchone()[0]
        recent = db.execute('''SELECT s.id, s.state_json, s.created_at, s.updated_at, p.title project_title,
                u.email owner_email, (r.session_id IS NOT NULL) has_report
            FROM lab_sessions s LEFT JOIN lab_projects p ON p.id=s.project_id
            LEFT JOIN lab_users u ON u.id=s.owner_id LEFT JOIN lab_reports r ON r.session_id=s.id
            ORDER BY s.updated_at DESC LIMIT 12''').fetchall()
    return {
        'users': {'by_role': {role: roles.get(role, 0) for role in ROLES}, 'active': sum(roles.values()),
                  'inactive': inactive},
        'projects': projects, 'sessions': sessions, 'sessions_last_7_days': week, 'reports': reports,
        'recent_sessions': [{'id': row['id'], 'project_title': row['project_title'], 'owner_email': row['owner_email'],
                             'created_at': row['created_at'], 'updated_at': row['updated_at'],
                             'has_report': bool(row['has_report']), **_session_counts(row['state_json'])}
                            for row in recent],
        'system': _system_status(),
    }


def _system_status() -> dict:
    from .bedrock_gateway import OPENAI_TASK_MODELS
    provider = os.environ.get('PTSSAM_AI_PROVIDER', 'bedrock').strip().lower()
    models = {task: os.environ.get(env, '').strip() or default for task, (env, default) in OPENAI_TASK_MODELS.items()}
    backend = os.environ.get('PTSSAM_VECTOR_BACKEND', 'sqlite').strip().lower()
    vectors: dict = {'backend': backend}
    if backend in ('pgvector', 'postgres', 'postgresql'):
        try:
            from .pg_vector_store import counts_by_kind
            vectors['counts'] = counts_by_kind()
            vectors['ok'] = True
        except Exception as exc:  # status page must render even when the DB is down
            vectors.update(ok=False, error=type(exc).__name__)
    elif backend == 'mariadb':
        try:
            from .mariadb_vector_store import MariaDBVectorStore
            store = MariaDBVectorStore(namespace='admin:status', model_id='status', dimensions=1024)
            with store._connect() as conn, conn.cursor() as cur:
                cur.execute(f'SELECT kind, COUNT(*) FROM {store._table} GROUP BY kind')
                vectors['counts'] = {kind: n for kind, n in cur.fetchall()}
            vectors['ok'] = True
        except Exception as exc:  # status page must render even when the DB is down
            vectors.update(ok=False, error=type(exc).__name__)
    return {'ai_provider': provider, 'ai_key_present': bool(os.environ.get('OPENAI_API_KEY', '').strip())
            if provider == 'openai' else None, 'models': models, 'embedding': 'BAAI/bge-m3', 'vectors': vectors}


@router.get('/users')
def list_users():
    with _db() as db:
        lab_store.attach_core_snapshot(db)   # 제안·회차·보고서는 ai_records 에 있다(PTSD-254)
        rows = db.execute('''SELECT u.id, u.email, u.role, u.is_active, u.created_at, u.last_login_at,
                (SELECT COUNT(*) FROM lab_projects p WHERE p.owner_id=u.id AND p.deleted_at IS NULL) project_count,
                (SELECT COUNT(*) FROM lab_sessions s WHERE s.owner_id=u.id) session_count
            FROM lab_users u ORDER BY u.created_at DESC''').fetchall()
    return {'users': [{**dict(row), 'is_active': bool(row['is_active'])} for row in rows],
            'roles': [{'key': role, 'label': ROLE_LABELS[role]} for role in ROLES], 'me': current_user.get()}


@router.post('/users')
def add_user(body: NewUser):
    try:
        user, generated = create_user(body.email, body.role, body.password)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=409 if '이미' in str(exc) else 422)
    return {'user': user, 'temporary_password': generated}


@router.patch('/users/{user_id}')
def update_user(user_id: str, body: UserPatch):
    if body.role is not None and body.role not in ROLES:
        return JSONResponse({'error': '역할은 USER, REVIEWER, ADMIN 중 하나여야 합니다.'}, status_code=422)
    if user_id == current_user.get():
        return JSONResponse({'error': '본인 계정의 역할이나 활성 상태는 바꿀 수 없습니다.'}, status_code=409)
    with _db() as db:
        row = db.execute('SELECT role, is_active FROM lab_users WHERE id=?', (user_id,)).fetchone()
        if row is None:
            return JSONResponse({'error': '사용자를 찾을 수 없습니다.'}, status_code=404)
        role = body.role if body.role is not None else row['role']
        active = int(body.is_active) if body.is_active is not None else row['is_active']
        losing_admin = row['role'] == 'ADMIN' and row['is_active'] and (role != 'ADMIN' or not active)
        if losing_admin and _active_admins(db) <= 1:
            return JSONResponse({'error': '활성 서비스 관리자가 최소 1명 있어야 합니다.'}, status_code=409)
        db.execute('UPDATE lab_users SET role=?, is_active=? WHERE id=?', (role, active, user_id))
        if role != row['role'] or active != row['is_active']:
            # Permissions changed: force a fresh login so no session keeps the old role.
            db.execute('DELETE FROM lab_auth_sessions WHERE user_id=?', (user_id,))
    return {'user': {'id': user_id, 'role': role, 'is_active': bool(active)}}


@router.post('/users/{user_id}/reset-password')
def reset_password(user_id: str):
    generated = _temp_password()
    with _db() as db:
        cursor = db.execute('UPDATE lab_users SET password_hash=? WHERE id=?',
                            (_password(generated, secrets.token_bytes(16)), user_id))
        if cursor.rowcount == 0:
            return JSONResponse({'error': '사용자를 찾을 수 없습니다.'}, status_code=404)
        db.execute('DELETE FROM lab_auth_sessions WHERE user_id=?', (user_id,))
    return {'temporary_password': generated}


@router.get('/projects')
def list_projects():
    with _db() as db:
        lab_store.attach_core_snapshot(db)   # 제안·회차·보고서는 ai_records 에 있다(PTSD-254)
        rows = db.execute('''SELECT p.id, p.title, p.created_at, p.updated_at, u.email owner_email,
                COUNT(s.id) session_count, MAX(s.updated_at) last_activity,
                SUM(CASE WHEN r.session_id IS NOT NULL THEN 1 ELSE 0 END) report_count
            FROM lab_projects p LEFT JOIN lab_users u ON u.id=p.owner_id
            LEFT JOIN lab_sessions s ON s.project_id=p.id LEFT JOIN lab_reports r ON r.session_id=s.id
            WHERE p.deleted_at IS NULL GROUP BY p.id, u.email ORDER BY COALESCE(MAX(s.updated_at), p.updated_at) DESC''').fetchall()
    return {'projects': [dict(row) for row in rows]}


@router.get('/personas')
def personas():
    try:
        data = json.loads(PERSONAS_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return JSONResponse({'error': '심사위원 페르소나 파일을 읽지 못했습니다.'}, status_code=500)
    return {'version': data.get('version'), 'status': data.get('status'), 'shared_rules': data.get('shared_rules', []),
            'personas': data.get('personas', []), 'source': PERSONAS_PATH.name}


# ---------------------------------------------------------------------------- AI / system logs

_LEVELS = {'DEBUG': 10, 'INFO': 20, 'WARNING': 30, 'ERROR': 40, 'CRITICAL': 50}


def _log_db():
    from .ai_log import connect
    db = connect()
    lab_store.attach_core_snapshot(db)   # 로그 화면의 제안·회차 제목 JOIN 용
    return db


def _since_default(hours: int = 24) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%S')


def _time_bound(value: str | None) -> str | None:
    """Accept 'YYYY-MM-DD', 'YYYY-MM-DDTHH:MM[:SS]' or ISO with Z; compare as UTC ISO strings."""
    value = (value or '').strip().replace(' ', 'T')
    if not value:
        return None
    if value.endswith('Z'):
        value = value[:-1]
    return value[:23]


def _limit(value: int, default: int = 50) -> int:
    try:
        return max(1, min(200, int(value)))
    except (TypeError, ValueError):
        return default


def _preview(text: str | None, size: int = 160) -> str:
    if not text:
        return ''
    try:
        data = json.loads(text)
        if isinstance(data, dict) and 'content' in data:
            data = data['content']
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError):
        pass
    text = ' '.join(str(text).split())
    return text if len(text) <= size else text[:size - 1] + '…'


def _json_or_text(value: str | None):
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return value


_AI_JOIN = '''FROM lab_ai_logs l LEFT JOIN lab_projects p ON p.id=l.project_id
    LEFT JOIN lab_sessions s ON s.id=l.round_id LEFT JOIN lab_users u ON u.id=l.user_id'''


@router.get('/ai-logs/stats')
def ai_log_stats(since: str | None = None):
    since = _time_bound(since) or _since_default()
    db = _log_db()
    try:
        rows = db.execute('''SELECT task, model, status, latency_ms, COALESCE(input_tokens,0) i, COALESCE(output_tokens,0) o
                             FROM lab_ai_logs WHERE created_at >= ?''', (since,)).fetchall()
        facets = {
            'tasks': [r[0] for r in db.execute('SELECT DISTINCT task FROM lab_ai_logs WHERE task IS NOT NULL ORDER BY task')],
            'models': [r[0] for r in db.execute('SELECT DISTINCT model FROM lab_ai_logs WHERE model IS NOT NULL ORDER BY model')],
            'purposes': [r[0] for r in db.execute('SELECT DISTINCT purpose FROM lab_ai_logs WHERE purpose IS NOT NULL ORDER BY purpose')],
            'projects': [{'id': r[0], 'title': r[1]} for r in db.execute(
                '''SELECT DISTINCT l.project_id, p.title FROM lab_ai_logs l LEFT JOIN lab_projects p ON p.id=l.project_id
                   WHERE l.project_id IS NOT NULL ORDER BY p.title''')],
        }
    finally:
        db.close()

    def summarize(items) -> dict:
        latencies = sorted(r['latency_ms'] for r in items if r['latency_ms'] is not None)
        calls = len(items)
        errors = sum(1 for r in items if r['status'] == 'ERROR')
        p95 = latencies[min(len(latencies) - 1, max(0, -(-95 * len(latencies) // 100) - 1))] if latencies else None
        return {'calls': calls, 'errors': errors, 'error_rate': round(errors / calls, 4) if calls else 0.0,
                'avg_latency_ms': round(sum(latencies) / len(latencies)) if latencies else None, 'p95_latency_ms': p95,
                'input_tokens': sum(r['i'] for r in items), 'output_tokens': sum(r['o'] for r in items)}

    def grouped(key: str) -> list[dict]:
        groups: dict = {}
        for row in rows:
            groups.setdefault(row[key] or '—', []).append(row)
        return sorted(({key: name, **summarize(items)} for name, items in groups.items()), key=lambda g: -g['calls'])

    llm = [row for row in rows if row['task'] != 'embedding']
    return {'since': since, 'total': summarize(rows), 'llm': summarize(llm),
            'embedding': summarize([row for row in rows if row['task'] == 'embedding']),
            'by_task': grouped('task'), 'by_model': grouped('model'), 'facets': facets}


@router.get('/ai-logs')
def ai_logs(task: str | None = None, status: str | None = None, model: str | None = None, purpose: str | None = None,
            project_id: str | None = None, round_id: str | None = None, q: str | None = None,
            since: str | None = None, until: str | None = None, limit: int = 50, before_id: int | None = None,
            exclude_embeddings: bool = False):
    limit = _limit(limit)
    clauses, params = [], []
    if exclude_embeddings and task != 'embedding':
        clauses.append("COALESCE(l.task,'')<>'embedding'")
    for column, value in (('l.task', task), ('l.model', model), ('l.purpose', purpose), ('l.project_id', project_id),
                          ('l.round_id', round_id)):
        if value:
            clauses.append(f'{column}=?'); params.append(value)
    if status:
        clauses.append('l.status=?'); params.append(status.upper())
    if since := _time_bound(since):
        clauses.append('l.created_at>=?'); params.append(since)
    if until := _time_bound(until):
        # A bare date means "through the end of that day".
        clauses.append('l.created_at<?' if len(until) > 10 else "l.created_at<date(?,'+1 day')"); params.append(until)
    if before_id:
        clauses.append('l.id<?'); params.append(before_id)
    if q and q.strip():
        like = f'%{q.strip()}%'
        clauses.append('(l.response_json LIKE ? OR l.error LIKE ? OR l.request_json LIKE ? OR l.system_prompt LIKE ?)')
        params += [like] * 4
    where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
    db = _log_db()
    try:
        rows = db.execute(f'''SELECT l.id, l.created_at, l.task, l.purpose, l.model, l.status, l.latency_ms, l.retry_count,
                l.input_tokens, l.output_tokens, l.reasoning_effort, l.project_id, l.round_id, l.turn_id, l.schema_name,
                p.title project_title, json_extract(s.state_json,'$.round_no') round_no, u.email user_email,
                substr(COALESCE(l.error, l.response_json), 1, 2000) preview_src
            {_AI_JOIN} {where} ORDER BY l.id DESC LIMIT ?''', [*params, limit]).fetchall()
    finally:
        db.close()
    items = []
    for row in rows:
        item = {key: row[key] for key in row.keys() if key != 'preview_src'}
        item['tokens'] = (row['input_tokens'] or 0) + (row['output_tokens'] or 0) if (row['input_tokens'] or row['output_tokens']) else None
        item['preview'] = _preview(row['preview_src'])
        items.append(item)
    return {'items': items, 'next_before_id': items[-1]['id'] if len(items) == limit else None}


@router.get('/ai-logs/{log_id}')
def ai_log_detail(log_id: int):
    db = _log_db()
    try:
        row = db.execute(f'''SELECT l.*, p.title project_title, json_extract(s.state_json,'$.round_no') round_no,
                s.project_id round_project_id, u.email user_email {_AI_JOIN} WHERE l.id=?''', (log_id,)).fetchone()
    finally:
        db.close()
    if row is None:
        return JSONResponse({'error': 'AI 로그를 찾을 수 없습니다.'}, status_code=404)
    detail = dict(row)
    detail['request'] = _json_or_text(detail.pop('request_json'))
    detail['response'] = _json_or_text(detail.pop('response_json'))
    return detail


@router.get('/app-logs')
def app_logs(level: str | None = None, logger: str | None = None, q: str | None = None, limit: int = 100,
             before_id: int | None = None, since: str | None = None):
    limit = _limit(limit, 100)
    clauses, params = [], []
    if level and level.upper() in _LEVELS:
        clauses.append('levelno>=?'); params.append(_LEVELS[level.upper()])
    if logger and logger.strip():
        clauses.append('(logger=? OR logger LIKE ?)'); params += [logger.strip(), logger.strip() + '.%']
    if q and q.strip():
        clauses.append('(message LIKE ? OR exc_text LIKE ?)'); params += [f'%{q.strip()}%'] * 2
    if since := _time_bound(since):
        clauses.append('created_at>=?'); params.append(since)
    if before_id:
        clauses.append('id<?'); params.append(before_id)
    where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
    db = _log_db()
    try:
        rows = db.execute(f'''SELECT id, created_at, level, logger, message, exc_text, user_id, project_id, round_id
                             FROM lab_app_logs {where} ORDER BY id DESC LIMIT ?''', [*params, limit]).fetchall()
        loggers = [r[0] for r in db.execute('SELECT DISTINCT logger FROM lab_app_logs ORDER BY logger LIMIT 200')]
    finally:
        db.close()
    items = [dict(row) for row in rows]
    return {'items': items, 'next_before_id': items[-1]['id'] if len(items) == limit else None, 'loggers': loggers}


# ---------------------------------------------------------------------------- flow trace (단계별 입출력)

@router.get('/flow-spec')
def flow_spec():
    """What each step of each flow takes and returns (static catalog, kept next to the code)."""
    from .flow_trace import FLOW_SPEC
    return {'flows': FLOW_SPEC}


@router.get('/flows')
def flow_runs(kind: str = 'analysis', limit: int = 30, before: str | None = None):
    from . import flow_trace
    try:
        return flow_trace.list_runs(kind, limit, before)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)


@router.get('/flows/{kind}/{run_id}')
def flow_run(kind: str, run_id: str):
    from . import flow_trace
    try:
        timeline = flow_trace.run_timeline(kind, run_id)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
    if timeline is None:
        return JSONResponse({'error': '실행 기록을 찾을 수 없습니다.'}, status_code=404)
    return timeline


@router.get('/rounds/{round_id}/queue')
def round_queue(round_id: str):
    from . import flow_trace
    return flow_trace.queue_state(round_id)


def main() -> None:
    parser = argparse.ArgumentParser(description='PT쌤 AI Lab 계정 관리')
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('create-user', help='계정 생성 (비밀번호를 비우면 임시 비밀번호 생성)')
    create.add_argument('--email', required=True)
    create.add_argument('--role', default='USER', choices=ROLES)
    create.add_argument('--prompt-password', action='store_true', help='비밀번호를 직접 입력')
    args = parser.parse_args()
    if args.command == 'create-user':
        password = getpass.getpass('비밀번호(12자 이상): ') if args.prompt_password else None
        if password is not None and len(password) < 12:
            raise SystemExit('비밀번호는 12자 이상이어야 합니다.')
        user, generated = create_user(args.email, args.role, password)
        print(f"생성됨: {user['email']} ({user['role']})")
        if generated:
            print(f'임시 비밀번호: {generated}')


if __name__ == '__main__':
    main()
