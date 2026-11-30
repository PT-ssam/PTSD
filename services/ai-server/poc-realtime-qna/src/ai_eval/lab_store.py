"""SQLite persistence for the single-user local AI lab, not a product auth store."""
from __future__ import annotations

import json
import os
import sqlite3
from . import dbconn
import uuid
from pathlib import Path


def _connect():
    path = Path(os.environ.get('PTSSAM_LAB_DB_PATH', '~/.local/share/ptssam/ai-lab.sqlite3')).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = dbconn.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript('''
        CREATE TABLE IF NOT EXISTS lab_projects (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, deleted_at TEXT
        );
        CREATE TABLE IF NOT EXISTS lab_sessions (
            id TEXT PRIMARY KEY, project_id TEXT REFERENCES lab_projects(id), state_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS lab_sessions_project ON lab_sessions(project_id, created_at);
        CREATE TABLE IF NOT EXISTS lab_reports (
            session_id TEXT PRIMARY KEY REFERENCES lab_sessions(id), report_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
    ''')
    for table in ('lab_projects', 'lab_sessions'):
        columns = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
        if 'owner_id' not in columns:
            try:
                db.execute(f'ALTER TABLE {table} ADD COLUMN owner_id TEXT')
            except sqlite3.OperationalError as exc:
                if 'duplicate column' not in str(exc).lower(): raise
    _migrate_proposals(db)
    return db


# v11 제안서(= lab_projects) 분석 상태 컬럼. 기존 행은 기본값 READY 로 남는다.
_PROPOSAL_COLUMNS = {
    'presentation_date': 'TEXT NULL',
    'status': "TEXT NOT NULL DEFAULT 'READY'",
    'progress': 'INTEGER DEFAULT 0',
    'stage': 'TEXT',
    'error': 'TEXT',
    'analysis_json': 'TEXT',
    'analysis_started_at': 'TEXT',
}
PROPOSAL_FILE_KINDS = ('RFP', 'PROPOSAL', 'EXPECTED_QA', 'PRESENTATION')


def _migrate_proposals(db) -> None:
    columns = {row['name'] for row in db.execute('PRAGMA table_info(lab_projects)')}
    for name, ddl in _PROPOSAL_COLUMNS.items():
        if name in columns:
            continue
        try:
            db.execute(f'ALTER TABLE lab_projects ADD COLUMN {name} {ddl}')
        except sqlite3.OperationalError as exc:  # another connection added it first
            if 'duplicate column' not in str(exc).lower(): raise
    db.execute('''CREATE TABLE IF NOT EXISTS lab_project_files (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES lab_projects(id),
        kind TEXT NOT NULL CHECK (kind IN ('RFP','PROPOSAL','EXPECTED_QA','PRESENTATION')),
        filename TEXT NOT NULL, size INTEGER NOT NULL, pages INTEGER NULL, stored_path TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    db.execute('CREATE INDEX IF NOT EXISTS lab_project_files_project ON lab_project_files(project_id, kind)')


def _owner():
    from .lab_auth import current_user
    return current_user.get()


def create_project(title: str) -> dict:
    title = title.strip()
    if not title or len(title) > 255:
        raise ValueError('프로젝트 이름은 1~255자여야 합니다.')
    project_id = str(uuid.uuid4())
    with _connect() as db:
        db.execute('INSERT INTO lab_projects(id,title,owner_id) VALUES (?,?,?)', (project_id, title, _owner()))
    return get_project(project_id)


def get_project(project_id: str) -> dict | None:
    with _connect() as db:
        row = db.execute('SELECT id,title,created_at,updated_at FROM lab_projects WHERE id=? AND deleted_at IS NULL AND (? IS NULL OR owner_id=?)', (project_id, _owner(), _owner())).fetchone()
    return dict(row) if row else None


def list_projects() -> list[dict]:
    with _connect() as db:
        rows = db.execute('SELECT id,title,created_at,updated_at FROM lab_projects WHERE deleted_at IS NULL AND (? IS NULL OR owner_id=?) ORDER BY updated_at DESC,id', (_owner(), _owner())).fetchall()
    return [dict(row) for row in rows]


def update_project(project_id: str, title: str) -> dict:
    title = title.strip()
    if not title or len(title) > 255:
        raise ValueError('프로젝트 이름은 1~255자여야 합니다.')
    with _connect() as db:
        result = db.execute('UPDATE lab_projects SET title=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND deleted_at IS NULL AND (? IS NULL OR owner_id=?)', (title, project_id, _owner(), _owner()))
        if not result.rowcount:
            raise KeyError(project_id)
    return get_project(project_id)


def delete_project(project_id: str) -> None:
    with _connect() as db:
        result = db.execute('UPDATE lab_projects SET deleted_at=CURRENT_TIMESTAMP WHERE id=? AND deleted_at IS NULL AND (? IS NULL OR owner_id=?)', (project_id, _owner(), _owner()))
        if not result.rowcount:
            raise KeyError(project_id)


def save_session(session_id: str, session: dict) -> None:
    project_id = session.get('project_id')
    if project_id and get_project(project_id) is None:
        raise ValueError('프로젝트를 찾을 수 없습니다.')
    encoded = json.dumps(session, ensure_ascii=False, allow_nan=False)
    with _connect() as db:
        db.execute('''INSERT INTO lab_sessions(id,project_id,state_json,owner_id) VALUES(?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET state_json=excluded.state_json,updated_at=CURRENT_TIMESTAMP WHERE lab_sessions.owner_id IS excluded.owner_id''',
          (session_id, project_id, encoded, _owner()))


def get_session(session_id: str) -> dict | None:
    with _connect() as db:
        row = db.execute('SELECT s.state_json FROM lab_sessions s LEFT JOIN lab_projects p ON p.id=s.project_id WHERE s.id=? AND (? IS NULL OR s.owner_id=?) AND (s.project_id IS NULL OR p.deleted_at IS NULL)', (session_id, _owner(), _owner())).fetchone()
    return json.loads(row['state_json']) if row else None


def list_sessions(project_id: str | None = None) -> list[dict]:
    with _connect() as db:
        rows = db.execute('SELECT id,project_id,state_json,created_at,updated_at FROM lab_sessions WHERE (? IS NULL OR project_id=?) AND (? IS NULL OR owner_id=?) AND (project_id IS NULL OR project_id IN (SELECT id FROM lab_projects WHERE deleted_at IS NULL)) ORDER BY created_at DESC,id', (project_id,project_id,_owner(),_owner())).fetchall()
    result = []
    for row in rows:
        state = json.loads(row['state_json'])
        result.append({'session_id': row['id'], 'project_id': row['project_id'], 'created_at': row['created_at'],
                       'updated_at': row['updated_at'], 'answered_count': len(state.get('history', [])),
                       'ended': bool(state.get('ended')), 'question_count': len(state.get('questions', []))})
    return result


def set_report(session_id: str, report: dict) -> None:
    if get_session(session_id) is None: raise KeyError(session_id)
    with _connect() as db:
        db.execute('''INSERT INTO lab_reports(session_id,report_json) VALUES(?,?) ON CONFLICT(session_id)
                      DO UPDATE SET report_json=excluded.report_json,updated_at=CURRENT_TIMESTAMP''',
                   (session_id, json.dumps(report, ensure_ascii=False, allow_nan=False)))


def get_report(session_id: str) -> dict | None:
    if get_session(session_id) is None: return None
    with _connect() as db:
        row = db.execute('SELECT report_json FROM lab_reports WHERE session_id=?', (session_id,)).fetchone()
    return json.loads(row['report_json']) if row else None


# ---------------------------------------------------------------------------
# v11 제안서 helpers. 분석 작업(백그라운드 스레드)에는 current_user 가 없으므로
# 소유자 검사가 필요한 함수는 owner_id 를 명시적으로 받는다.

_PROPOSAL_SELECT = ('SELECT id,title,owner_id,created_at,updated_at,presentation_date,status,progress,stage,error,'
                    'analysis_json,analysis_started_at FROM lab_projects')


def data_root() -> Path:
    """Directory for uploaded files and recordings: PTSSAM_DATA_DIR, else next to the lab DB."""
    configured = os.environ.get('PTSSAM_DATA_DIR', '').strip()
    if configured:
        return Path(configured).expanduser()
    return Path(os.environ.get('PTSSAM_LAB_DB_PATH', '~/.local/share/ptssam/ai-lab.sqlite3')).expanduser().parent


def create_proposal(title: str, presentation_date: str | None, owner_id: str | None, started_at: str) -> str:
    title = title.strip()
    if not title or len(title) > 255:
        raise ValueError('제안서 이름은 1~255자여야 합니다.')
    project_id = str(uuid.uuid4())
    with _connect() as db:
        db.execute('''INSERT INTO lab_projects(id,title,owner_id,presentation_date,status,progress,stage,analysis_started_at)
                      VALUES (?,?,?,?,'ANALYZING',0,'문서 읽기',?)''', (project_id, title, owner_id, presentation_date, started_at))
    return project_id


def get_proposal(project_id: str, owner_id: str | None) -> dict | None:
    """Owner-scoped (owner_id=None only for trusted background code) row incl. analysis fields."""
    with _connect() as db:
        row = db.execute(_PROPOSAL_SELECT + ' WHERE id=? AND deleted_at IS NULL AND (? IS NULL OR owner_id=?)',
                         (project_id, owner_id, owner_id)).fetchone()
    return dict(row) if row else None


def list_proposals(owner_id: str | None) -> list[dict]:
    with _connect() as db:
        rows = db.execute(_PROPOSAL_SELECT + ' WHERE deleted_at IS NULL AND (? IS NULL OR owner_id=?) '
                          'ORDER BY created_at DESC,id', (owner_id, owner_id)).fetchall()
    return [dict(row) for row in rows]


_UPDATABLE = frozenset({'title', 'presentation_date', 'status', 'progress', 'stage', 'error', 'analysis_json',
                        'analysis_started_at'})


def update_proposal(project_id: str, *, expect_started_at: str | None = None, **fields) -> bool:
    """Update analysis fields. With expect_started_at, only if that analysis run is still current."""
    unknown = set(fields) - _UPDATABLE
    if unknown or not fields:
        raise ValueError(f'invalid proposal fields: {sorted(unknown)}')
    assignments = ','.join(f'{name}=?' for name in fields)
    sql = f'UPDATE lab_projects SET {assignments},updated_at=CURRENT_TIMESTAMP WHERE id=? AND deleted_at IS NULL'
    params = [*fields.values(), project_id]
    if expect_started_at is not None:
        sql += ' AND analysis_started_at=?'
        params.append(expect_started_at)
    with _connect() as db:
        return db.execute(sql, params).rowcount > 0


def soft_delete_proposal(project_id: str, owner_id: str | None) -> bool:
    with _connect() as db:
        return db.execute('UPDATE lab_projects SET deleted_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP '
                          'WHERE id=? AND deleted_at IS NULL AND (? IS NULL OR owner_id=?)',
                          (project_id, owner_id, owner_id)).rowcount > 0


# ── 삭제된 제안(11.18 시안: 사용자 삭제는 soft delete, 관리자가 '삭제된 제안'에서 되돌리기 · 완전 삭제) ──

def list_deleted_proposals() -> list[dict]:
    """모든 사용자의 삭제된 제안(관리자 전용 화면). 최근에 삭제한 것부터."""
    with _connect() as db:
        rows = db.execute('SELECT id,title,presentation_date,status,owner_id,deleted_at FROM lab_projects '
                          'WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC,id').fetchall()
    return [dict(row) for row in rows]


def get_deleted_proposal(project_id: str) -> dict | None:
    with _connect() as db:
        row = db.execute('SELECT id,title,presentation_date,status,owner_id,deleted_at FROM lab_projects '
                         'WHERE id=? AND deleted_at IS NOT NULL', (project_id,)).fetchone()
    return dict(row) if row else None


def count_project_rounds(project_id: str) -> int:
    with _connect() as db:
        rows = db.execute('SELECT state_json FROM lab_sessions WHERE project_id=?', (project_id,)).fetchall()
    count = 0
    for row in rows:
        try:
            count += json.loads(row['state_json']).get('kind') == 'round'
        except (TypeError, ValueError, AttributeError):
            continue
    return count


def restore_proposal(project_id: str, interrupted_message: str) -> bool:
    """삭제 표시를 지운다. 삭제로 멈춘 분석(ANALYZING)은 다시 분석할 수 있게 FAILED로 바꾼다."""
    with _connect() as db:
        changed = db.execute('UPDATE lab_projects SET deleted_at=NULL,updated_at=CURRENT_TIMESTAMP '
                             'WHERE id=? AND deleted_at IS NOT NULL', (project_id,)).rowcount > 0
        if changed:
            db.execute("UPDATE lab_projects SET status='FAILED',error=? WHERE id=? AND status='ANALYZING'",
                       (interrupted_message, project_id))
    return changed


# 제안에 딸린 행(테이블이 아직 없을 수 있음: 해당 기능을 한 번도 안 쓴 DB)
_PROJECT_CHILD_DELETES = (
    'DELETE FROM lab_judge_panels WHERE project_id=?',
    'DELETE FROM lab_practice_quiz WHERE project_id=?',
    'DELETE FROM lab_practice_scores WHERE project_id=?',
    'UPDATE lab_schedules SET project_id=NULL WHERE project_id=?',   # 개인 일정은 남기고 제안 연결만 끊음
    'DELETE FROM lab_term_dictionary WHERE project_id=?',            # 용어 사전
    'DELETE FROM lab_term_vocab WHERE project_id=?',
)


def purge_proposal_rows(project_id: str) -> bool:
    """삭제된 제안의 DB 행을 모두 지운다(되돌릴 수 없음). 파일 · 녹음 · 벡터는 호출한 쪽이 지운다."""
    with _connect() as db:
        if db.execute('SELECT 1 FROM lab_projects WHERE id=? AND deleted_at IS NOT NULL', (project_id,)).fetchone() is None:
            return False
        db.execute('DELETE FROM lab_reports WHERE session_id IN (SELECT id FROM lab_sessions WHERE project_id=?)',
                   (project_id,))
        db.execute('DELETE FROM lab_sessions WHERE project_id=?', (project_id,))
        db.execute('DELETE FROM lab_project_files WHERE project_id=?', (project_id,))
        for sql in _PROJECT_CHILD_DELETES:
            try:
                db.execute(sql, (project_id,))
            except sqlite3.OperationalError as exc:
                if 'no such table' not in str(exc).lower():
                    raise
        db.execute('DELETE FROM lab_projects WHERE id=?', (project_id,))
    return True


def mark_interrupted_analyses(message: str) -> int:
    """Called once per process: an ANALYZING row cannot have a live job after a restart."""
    with _connect() as db:
        return db.execute("UPDATE lab_projects SET status='FAILED',error=?,updated_at=CURRENT_TIMESTAMP "
                          "WHERE status='ANALYZING' AND deleted_at IS NULL", (message,)).rowcount


def add_project_file(project_id: str, *, file_id: str, kind: str, filename: str, size: int, stored_path: str,
                     pages: int | None = None) -> None:
    if kind not in PROPOSAL_FILE_KINDS:
        raise ValueError(f'invalid file kind: {kind}')
    with _connect() as db:
        db.execute('INSERT INTO lab_project_files(id,project_id,kind,filename,size,pages,stored_path) VALUES (?,?,?,?,?,?,?)',
                   (file_id, project_id, kind, filename, size, pages, stored_path))


def list_project_files(project_id: str) -> list[dict]:
    with _connect() as db:
        rows = db.execute('SELECT id,project_id,kind,filename,size,pages,stored_path,created_at FROM lab_project_files '
                          'WHERE project_id=? ORDER BY created_at,rowid', (project_id,)).fetchall()
    return [dict(row) for row in rows]


def set_project_file_pages(file_id: str, pages: int | None) -> None:
    with _connect() as db:
        db.execute('UPDATE lab_project_files SET pages=? WHERE id=?', (pages, file_id))


def delete_project_files(project_id: str, file_ids: list[str] | None = None) -> list[dict]:
    """Delete file rows (all, or the given ids) and return them so the caller can remove the blobs."""
    rows = [row for row in list_project_files(project_id) if file_ids is None or row['id'] in file_ids]
    with _connect() as db:
        db.executemany('DELETE FROM lab_project_files WHERE id=?', [(row['id'],) for row in rows])
    return rows


def list_project_session_states(project_id: str) -> list[dict]:
    """All sessions of a project (legacy and v11 rounds) with parsed state and report, oldest first."""
    with _connect() as db:
        rows = db.execute('SELECT s.id,s.state_json,s.created_at,r.report_json FROM lab_sessions s '
                          'LEFT JOIN lab_reports r ON r.session_id=s.id WHERE s.project_id=? '
                          'ORDER BY s.created_at,s.id', (project_id,)).fetchall()
    result = []
    for row in rows:
        try:
            state = json.loads(row['state_json'])
        except (TypeError, ValueError):
            state = {}
        report = None
        if row['report_json']:
            try:
                report = json.loads(row['report_json'])
            except ValueError:
                report = None
        result.append({'id': row['id'], 'created_at': row['created_at'], 'state': state, 'report': report})
    return result
