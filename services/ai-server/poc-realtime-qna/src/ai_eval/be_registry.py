"""BE id ↔ PoC id 매핑 (BE 연동 P-05·P-06·P-07 공용). 같은 SQLite 파일(lab_store), 테이블은 처음 쓸 때 만든다.

  ai_be_projects   BE projectId → PoC project id (+ BE fileId → PoC file id)
  ai_be_personas   BE personaId → (PoC project id, judge key J1..J5, field code)
  ai_be_sessions   BE sessionId → (PoC round id, PoC project id, mode)
  ai_be_questions  questionRef  → (PoC project id, PoC question id, BE personaId)

운영(PostgreSQL)에서는 ai 스키마의 같은 이름 테이블로 옮긴다. 키는 모두 문자열로 저장한다(BE BIGINT도 문자열).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import lab_store

_SCHEMA = '''
CREATE TABLE IF NOT EXISTS ai_be_projects (
    be_project_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, file_map TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_be_personas (
    be_persona_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, judge_key TEXT NOT NULL, field_code TEXT,
    voice TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_be_sessions (
    be_session_id TEXT PRIMARY KEY, round_id TEXT NOT NULL, project_id TEXT NOT NULL, mode TEXT,
    ended_at TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_be_questions (
    question_ref TEXT PRIMARY KEY, project_id TEXT NOT NULL, question_id TEXT NOT NULL, be_persona_id TEXT
);
'''


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _db():
    db = lab_store._connect()
    db.executescript(_SCHEMA)
    return db


def link_project(be_project_id: str, project_id: str, file_map: dict[str, str] | None = None) -> None:
    """file_map: BE fileId → PoC file id."""
    with _db() as db:
        db.execute('INSERT OR REPLACE INTO ai_be_projects VALUES (?,?,?,?)',
                   (str(be_project_id), project_id, json.dumps(file_map or {}), _now()))


def project_for(be_project_id: str) -> tuple[str, dict[str, str]] | None:
    with _db() as db:
        row = db.execute('SELECT project_id, file_map FROM ai_be_projects WHERE be_project_id=?',
                         (str(be_project_id),)).fetchone()
    return (row['project_id'], json.loads(row['file_map'])) if row else None


def link_persona(be_persona_id, project_id: str, judge_key: str, field_code: str | None = None,
                 voice: str | None = None) -> None:
    with _db() as db:
        db.execute('INSERT OR REPLACE INTO ai_be_personas VALUES (?,?,?,?,?,?)',
                   (str(be_persona_id), project_id, judge_key, field_code, voice, _now()))


def personas_for(project_id: str) -> dict[str, dict]:
    """BE personaId → {judge_key, field_code, voice}."""
    with _db() as db:
        rows = db.execute('SELECT * FROM ai_be_personas WHERE project_id=?', (project_id,)).fetchall()
    return {row['be_persona_id']: {'judge_key': row['judge_key'], 'field_code': row['field_code'],
                                   'voice': row['voice']} for row in rows}


def link_session(be_session_id, round_id: str, project_id: str, mode: str | None = None) -> None:
    with _db() as db:
        db.execute('INSERT OR REPLACE INTO ai_be_sessions (be_session_id, round_id, project_id, mode, updated_at) '
                   'VALUES (?,?,?,?,?)', (str(be_session_id), round_id, project_id, mode, _now()))


def end_session(be_session_id) -> None:
    with _db() as db:
        db.execute('UPDATE ai_be_sessions SET ended_at=?, updated_at=? WHERE be_session_id=?',
                   (_now(), _now(), str(be_session_id)))


def session_for(be_session_id) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT * FROM ai_be_sessions WHERE be_session_id=?', (str(be_session_id),)).fetchone()
    return dict(row) if row else None


def link_questions(project_id: str, rows: list[tuple[str, str, str | None]]) -> None:
    """rows: (questionRef, PoC question id, BE personaId)."""
    with _db() as db:
        db.executemany('INSERT OR REPLACE INTO ai_be_questions VALUES (?,?,?,?)',
                       [(ref, project_id, qid, str(pid) if pid is not None else None) for ref, qid, pid in rows])


def question_for(question_ref: str) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT * FROM ai_be_questions WHERE question_ref=?', (question_ref,)).fetchone()
    return dict(row) if row else None
