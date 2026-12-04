"""AI lab 저장소. 제안(프로젝트)·분석 원본·회차·보고서·파일 행은 ai_records(ai_state 문서)에 둔다 — PTSD-254.

  lab_projects       제안(프로젝트) 메타데이터 · 분석 상태                          tag = status
  lab_analysis       분석 원본(analysis JSON). 진행률을 자주 쓰는 메타데이터와 문서를 나눈다
  lab_sessions       회차·연습 세션 상태(state)                                     tag = project_id
  lab_reports        회차 보고서
  lab_project_files  업로드 파일 행(파일 본문은 data_root 아래)                      tag = project_id

PTSSAM_STATE_BACKEND=be 이면 BE 내부 API(→ RDS), 기본은 ai-state.sqlite3.
사용자·로그·용어 사전·일정 같은 PoC 화면용 테이블은 그대로 lab SQLite(_connect)에 있다.
관리자·흐름 추적 화면의 SQL JOIN 은 attach_core_snapshot(db) 이 같은 모양의 임시 테이블을 만들어 준다.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import dbconn
from .ai_records import Table, key, now_seq

PROJECTS = Table('lab_projects')
ANALYSIS = Table('lab_analysis', tag_of=lambda row: None)
SESSIONS = Table('lab_sessions', tag_of=lambda row: row.get('project_id'))
REPORTS = Table('lab_reports', tag_of=lambda row: None)
FILES = Table('lab_project_files', tag_of=lambda row: row.get('project_id'))

PROPOSAL_FILE_KINDS = ('RFP', 'PROPOSAL', 'EXPECTED_QA', 'PRESENTATION')


def _connect():
    """lab SQLite(PoC 화면용 테이블: 사용자·로그·일정·용어 사전 …)."""
    path = Path(os.environ.get('PTSSAM_LAB_DB_PATH', '~/.local/share/ptssam/ai-lab.sqlite3')).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = dbconn.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def _ts() -> str:
    """SQLite CURRENT_TIMESTAMP 와 같은 모양(UTC 'YYYY-MM-DD HH:MM:SS')."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _visible(row: dict | None, owner) -> bool:
    return bool(row) and row.get('deleted_at') is None and (owner is None or row.get('owner_id') == owner)


def _project_row(project_id: str) -> dict | None:
    return PROJECTS.get(key(project_id)) if project_id else None


def _owner():
    from .lab_auth import current_user
    return current_user.get()


def create_project(title: str) -> dict:
    title = title.strip()
    if not title or len(title) > 255:
        raise ValueError('프로젝트 이름은 1~255자여야 합니다.')
    project_id = str(uuid.uuid4())
    now = _ts()
    PROJECTS.put(key(project_id), {'id': project_id, 'title': title, 'owner_id': _owner(), 'created_at': now,
                                   'updated_at': now, 'deleted_at': None, 'presentation_date': None, 'status': 'READY',
                                   'progress': 0, 'stage': None, 'error': None, 'analysis_started_at': None,
                                   'seq': now_seq()})
    return get_project(project_id)


def get_project(project_id: str) -> dict | None:
    row = _project_row(project_id)
    if not _visible(row, _owner()):
        return None
    return {k: row[k] for k in ('id', 'title', 'created_at', 'updated_at')}


def list_projects() -> list[dict]:
    owner = _owner()
    rows = [row for row in PROJECTS.list() if _visible(row, owner)]
    rows.sort(key=lambda row: row['id'])
    rows.sort(key=lambda row: (row['updated_at'], row.get('seq') or 0), reverse=True)
    return [{k: row[k] for k in ('id', 'title', 'created_at', 'updated_at')} for row in rows]


def update_project(project_id: str, title: str) -> dict:
    title = title.strip()
    if not title or len(title) > 255:
        raise ValueError('프로젝트 이름은 1~255자여야 합니다.')
    owner = _owner()
    if not PROJECTS.set(key(project_id), when=lambda row: _visible(row, owner), title=title, updated_at=_ts()):
        raise KeyError(project_id)
    return get_project(project_id)


def delete_project(project_id: str) -> None:
    owner = _owner()
    if not PROJECTS.set(key(project_id), when=lambda row: _visible(row, owner), deleted_at=_ts()):
        raise KeyError(project_id)


def _session_visible(row: dict | None, owner) -> bool:
    if not row or (owner is not None and row.get('owner_id') != owner):
        return False
    project_id = row.get('project_id')
    return not project_id or (_project_row(project_id) or {}).get('deleted_at') is None


def save_session(session_id: str, session: dict) -> None:
    project_id = session.get('project_id')
    if project_id and get_project(project_id) is None:
        raise ValueError('프로젝트를 찾을 수 없습니다.')
    owner, now = _owner(), _ts()

    def change(row):
        if row is not None and row.get('owner_id') != owner:
            return None                                   # 다른 사용자의 세션은 덮지 않는다
        base = row or {'id': session_id, 'project_id': project_id, 'owner_id': owner, 'created_at': now, 'seq': now_seq()}
        return {**base, 'state': session, 'updated_at': now}
    SESSIONS.update(key(session_id), change)


def get_session(session_id: str) -> dict | None:
    row = SESSIONS.get(key(session_id))
    return row['state'] if _session_visible(row, _owner()) else None


def _sessions(project_id: str | None = None) -> list[dict]:
    rows = SESSIONS.list(tag=project_id) if project_id else SESSIONS.list()
    return [row for row in rows if project_id is None or row.get('project_id') == project_id]


def list_sessions(project_id: str | None = None) -> list[dict]:
    owner = _owner()
    rows = [row for row in _sessions(project_id) if _session_visible(row, owner)]
    rows.sort(key=lambda row: row['id'])
    rows.sort(key=lambda row: (row['created_at'], row.get('seq') or 0), reverse=True)
    result = []
    for row in rows:
        state = row['state'] or {}
        result.append({'session_id': row['id'], 'project_id': row['project_id'], 'created_at': row['created_at'],
                       'updated_at': row['updated_at'], 'answered_count': len(state.get('history', [])),
                       'ended': bool(state.get('ended')), 'question_count': len(state.get('questions', []))})
    return result


def set_report(session_id: str, report: dict) -> None:
    if get_session(session_id) is None: raise KeyError(session_id)
    REPORTS.put(key(session_id), {'session_id': session_id, 'report': report, 'updated_at': _ts()})


def get_report(session_id: str) -> dict | None:
    if get_session(session_id) is None: return None
    row = REPORTS.get(key(session_id))
    return row['report'] if row else None


# ---------------------------------------------------------------------------
# v11 제안서 helpers. 분석 작업(백그라운드 스레드)에는 current_user 가 없으므로
# 소유자 검사가 필요한 함수는 owner_id 를 명시적으로 받는다.

_PROPOSAL_FIELDS = ('id', 'title', 'owner_id', 'created_at', 'updated_at', 'presentation_date', 'status', 'progress',
                   'stage', 'error', 'error_code', 'analysis_started_at', 'be_scope')


def _proposal(row: dict, with_analysis: bool = True) -> dict:
    out = {k: row.get(k) for k in _PROPOSAL_FIELDS}
    analysis = (ANALYSIS.get(key(row['id'])) or {}).get('analysis') if with_analysis else None
    out['analysis_json'] = json.dumps(analysis, ensure_ascii=False) if analysis is not None else None
    return out


def data_root() -> Path:
    """Directory for uploaded files and recordings: PTSSAM_DATA_DIR, else next to the lab DB."""
    configured = os.environ.get('PTSSAM_DATA_DIR', '').strip()
    if configured:
        return Path(configured).expanduser()
    return Path(os.environ.get('PTSSAM_LAB_DB_PATH', '~/.local/share/ptssam/ai-lab.sqlite3')).expanduser().parent


def create_proposal(title: str, presentation_date: str | None, owner_id: str | None, started_at: str,
                    be_scope: dict | None = None) -> str:
    """be_scope: BE 초안 작업에서 만든 제안이면 BE 원문 검색 범위(be_evidence.scope_from_request)."""
    title = title.strip()
    if not title or len(title) > 255:
        raise ValueError('제안서 이름은 1~255자여야 합니다.')
    project_id, now = str(uuid.uuid4()), _ts()
    PROJECTS.put(key(project_id), {'id': project_id, 'title': title, 'owner_id': owner_id, 'created_at': now,
                                   'updated_at': now, 'deleted_at': None, 'presentation_date': presentation_date,
                                   'status': 'ANALYZING', 'progress': 0, 'stage': '문서 읽기', 'error': None,
                                   'analysis_started_at': started_at, 'seq': now_seq(), 'be_scope': be_scope})
    return project_id


def get_proposal(project_id: str, owner_id: str | None) -> dict | None:
    """Owner-scoped (owner_id=None only for trusted background code) row incl. analysis fields."""
    row = _project_row(project_id)
    return _proposal(row) if _visible(row, owner_id) else None


def list_proposals(owner_id: str | None) -> list[dict]:
    rows = [row for row in PROJECTS.list() if _visible(row, owner_id)]
    rows.sort(key=lambda row: row['id'])
    rows.sort(key=lambda row: (row['created_at'], row.get('seq') or 0), reverse=True)
    return [_proposal(row) for row in rows]


_UPDATABLE = frozenset({'title', 'presentation_date', 'status', 'progress', 'stage', 'error', 'error_code', 'analysis_json',
                        'analysis_started_at'})


def update_proposal(project_id: str, *, expect_started_at: str | None = None, **fields) -> bool:
    """Update analysis fields. With expect_started_at, only if that analysis run is still current.
    analysis_json 은 분석 원본 문서(lab_analysis)에, 나머지는 제안 문서에 쓴다(제안 조건이 맞을 때만)."""
    unknown = set(fields) - _UPDATABLE
    if unknown or not fields:
        raise ValueError(f'invalid proposal fields: {sorted(unknown)}')
    analysis_json = fields.pop('analysis_json', None) if 'analysis_json' in fields else ...

    def when(row):
        return row.get('deleted_at') is None and (expect_started_at is None
                                                  or row.get('analysis_started_at') == expect_started_at)
    if not PROJECTS.set(key(project_id), when=when, updated_at=_ts(), **fields):
        return False
    if analysis_json is not ...:
        if analysis_json is None:
            ANALYSIS.delete(key(project_id))
        else:
            ANALYSIS.put(key(project_id), {'project_id': project_id, 'analysis': json.loads(analysis_json),
                                           'updated_at': _ts()})
    return True


def soft_delete_proposal(project_id: str, owner_id: str | None) -> bool:
    now = _ts()
    return PROJECTS.set(key(project_id), when=lambda row: _visible(row, owner_id), deleted_at=now, updated_at=now)


# ── 삭제된 제안(11.18 시안: 사용자 삭제는 soft delete, 관리자가 '삭제된 제안'에서 되돌리기 · 완전 삭제) ──

_DELETED_FIELDS = ('id', 'title', 'presentation_date', 'status', 'owner_id', 'deleted_at')


def list_deleted_proposals() -> list[dict]:
    """모든 사용자의 삭제된 제안(관리자 전용 화면). 최근에 삭제한 것부터."""
    rows = [row for row in PROJECTS.list() if row.get('deleted_at') is not None]
    rows.sort(key=lambda row: row['id'])
    rows.sort(key=lambda row: row['deleted_at'], reverse=True)
    return [{k: row.get(k) for k in _DELETED_FIELDS} for row in rows]


def get_deleted_proposal(project_id: str) -> dict | None:
    row = _project_row(project_id)
    return {k: row.get(k) for k in _DELETED_FIELDS} if row and row.get('deleted_at') is not None else None


def count_project_rounds(project_id: str) -> int:
    return sum(1 for row in _sessions(project_id) if (row.get('state') or {}).get('kind') == 'round')


def restore_proposal(project_id: str, interrupted_message: str) -> bool:
    """삭제 표시를 지운다. 삭제로 멈춘 분석(ANALYZING)은 다시 분석할 수 있게 FAILED로 바꾼다."""
    def change(row):
        if row is None or row.get('deleted_at') is None:
            return None
        row = {**row, 'deleted_at': None, 'updated_at': _ts()}
        if row.get('status') == 'ANALYZING':
            row.update(status='FAILED', error=interrupted_message)
        return row
    return PROJECTS.update(key(project_id), change) is not None


# 제안에 딸린 lab SQLite 행(테이블이 아직 없을 수 있음: 해당 기능을 한 번도 안 쓴 DB)
_PROJECT_CHILD_DELETES = (
    'DELETE FROM lab_judge_panels WHERE project_id=?',
    'DELETE FROM lab_practice_quiz WHERE project_id=?',
    'DELETE FROM lab_practice_scores WHERE project_id=?',
    'UPDATE lab_schedules SET project_id=NULL WHERE project_id=?',   # 개인 일정은 남기고 제안 연결만 끊음
)


def purge_proposal_rows(project_id: str) -> bool:
    """삭제된 제안의 행을 모두 지운다(되돌릴 수 없음). 파일 · 녹음 · 벡터는 호출한 쪽이 지운다."""
    row = _project_row(project_id)
    if row is None or row.get('deleted_at') is None:
        return False
    for session in _sessions(project_id):
        REPORTS.delete(key(session['id']))
        SESSIONS.delete(key(session['id']))
    for item in FILES.list(tag=project_id):
        if item.get('project_id') == project_id:
            FILES.delete(key(item['id']))
    with _connect() as db:
        for sql in _PROJECT_CHILD_DELETES:
            try:
                db.execute(sql, (project_id,))
            except sqlite3.OperationalError as exc:
                if 'no such table' not in str(exc).lower():
                    raise
    from .term_dictionary import purge_project as purge_terms   # 용어 사전(ai_records)
    purge_terms(project_id)
    ANALYSIS.delete(key(project_id))
    PROJECTS.delete(key(project_id))
    return True


def mark_interrupted_analyses(message: str) -> int:
    """Called once per process: an ANALYZING row cannot have a live job after a restart."""
    changed = 0
    for row in PROJECTS.list(tag='ANALYZING'):
        changed += PROJECTS.set(key(row['id']), when=lambda r: r.get('status') == 'ANALYZING' and r.get('deleted_at') is None,
                                status='FAILED', error=message, updated_at=_ts())
    return changed


def add_project_file(project_id: str, *, file_id: str, kind: str, filename: str, size: int, stored_path: str,
                     pages: int | None = None, be_file_id: str | None = None) -> None:
    if kind not in PROPOSAL_FILE_KINDS:
        raise ValueError(f'invalid file kind: {kind}')
    if not FILES.insert(key(file_id), {'id': file_id, 'project_id': project_id, 'kind': kind, 'filename': filename,
                                       'size': size, 'pages': pages, 'stored_path': stored_path, 'be_file_id': be_file_id, 'created_at': _ts(),
                                       'seq': now_seq()}):
        raise sqlite3.IntegrityError(f'file id already exists: {file_id}')


_FILE_FIELDS = ('id', 'project_id', 'kind', 'filename', 'size', 'pages', 'stored_path', 'created_at', 'be_file_id')


def list_project_files(project_id: str) -> list[dict]:
    rows = [row for row in FILES.list(tag=project_id) if row.get('project_id') == project_id]
    rows.sort(key=lambda row: (row['created_at'], row.get('seq') or 0))
    return [{k: row.get(k) for k in _FILE_FIELDS} for row in rows]


def set_project_file_pages(file_id: str, pages: int | None) -> None:
    FILES.set(key(file_id), pages=pages)


def delete_project_files(project_id: str, file_ids: list[str] | None = None) -> list[dict]:
    """Delete file rows (all, or the given ids) and return them so the caller can remove the blobs."""
    rows = [row for row in list_project_files(project_id) if file_ids is None or row['id'] in file_ids]
    for row in rows:
        FILES.delete(key(row['id']))
    return rows


def list_project_session_states(project_id: str) -> list[dict]:
    """All sessions of a project (legacy and v11 rounds) with parsed state and report, oldest first."""
    rows = _sessions(project_id)
    rows.sort(key=lambda row: row['id'])
    rows.sort(key=lambda row: (row['created_at'], row.get('seq') or 0))
    result = []
    for row in rows:
        report = REPORTS.get(key(row['id']))
        result.append({'id': row['id'], 'created_at': row['created_at'], 'state': row.get('state') or {},
                       'report': report['report'] if report else None})
    return result


# ---------------------------------------------------------------- 호환: 관리자 · 흐름 추적 화면의 SQL JOIN

def attach_core_snapshot(db) -> None:
    """이 SQLite 연결에 lab_projects · lab_sessions · lab_reports 임시 테이블(TEMP)을 만든다(읽기 전용 화면용).

    TEMP 테이블은 같은 이름의 본 테이블보다 먼저 찾아지므로 예전 JOIN SQL 을 그대로 쓸 수 있다.
    analysis_json 은 분석 원본이 있으면 '1'(존재 여부만), report_json 은 '{}' 로 둔다."""
    if not isinstance(db, sqlite3.Connection):
        return
    db.executescript('''
        DROP TABLE IF EXISTS temp.lab_projects; DROP TABLE IF EXISTS temp.lab_sessions; DROP TABLE IF EXISTS temp.lab_reports;
        CREATE TEMP TABLE lab_projects (id TEXT PRIMARY KEY, title TEXT, owner_id TEXT, created_at TEXT, updated_at TEXT,
            deleted_at TEXT, presentation_date TEXT, status TEXT, progress INTEGER, stage TEXT, error TEXT,
            analysis_json TEXT, analysis_started_at TEXT);
        CREATE TEMP TABLE lab_sessions (id TEXT PRIMARY KEY, project_id TEXT, owner_id TEXT, state_json TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TEMP TABLE lab_reports (session_id TEXT PRIMARY KEY, report_json TEXT, updated_at TEXT);
    ''')
    analysed = {row['project_id'] for row in ANALYSIS.list()}
    db.executemany('INSERT INTO temp.lab_projects VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   [(r['id'], r.get('title'), r.get('owner_id'), r.get('created_at'), r.get('updated_at'),
                     r.get('deleted_at'), r.get('presentation_date'), r.get('status'), r.get('progress'), r.get('stage'),
                     r.get('error'), '1' if r['id'] in analysed else None, r.get('analysis_started_at'))
                    for r in PROJECTS.list()])
    db.executemany('INSERT INTO temp.lab_sessions VALUES (?,?,?,?,?,?)',
                   [(r['id'], r.get('project_id'), r.get('owner_id'), json.dumps(r.get('state') or {}, ensure_ascii=False),
                     r.get('created_at'), r.get('updated_at')) for r in SESSIONS.list()])
    db.executemany('INSERT INTO temp.lab_reports VALUES (?,?,?)',
                   [(r['session_id'], '{}', r.get('updated_at')) for r in REPORTS.list()])


# ---------------------------------------------------------------- 테스트·도구용: 분석이 끝난 제안을 바로 만든다

def seed_project(project_id: str, *, title: str, owner_id: str | None, status: str = 'READY',
                 analysis: dict | None = None, presentation_date: str | None = None) -> str:
    now = _ts()
    PROJECTS.put(key(project_id), {'id': project_id, 'title': title, 'owner_id': owner_id, 'created_at': now,
                                   'updated_at': now, 'deleted_at': None, 'presentation_date': presentation_date,
                                   'status': status, 'progress': 100 if status == 'READY' else 0, 'stage': None,
                                   'error': None, 'analysis_started_at': None, 'seq': now_seq()})
    if analysis is not None:
        ANALYSIS.put(key(project_id), {'project_id': project_id, 'analysis': analysis, 'updated_at': now})
    return project_id


def seed_file(project_id: str, file_id: str, kind: str, filename: str, size: int, stored_path: str) -> bool:
    """INSERT OR IGNORE 와 같다(같은 id 가 있으면 그대로 둔다)."""
    return FILES.insert(key(file_id), {'id': file_id, 'project_id': project_id, 'kind': kind, 'filename': filename,
                                       'size': size, 'pages': None, 'stored_path': stored_path, 'created_at': _ts(),
                                       'seq': now_seq()})
