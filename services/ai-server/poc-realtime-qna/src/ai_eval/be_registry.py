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
CREATE TABLE IF NOT EXISTS ai_be_persona_questions (
    question_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, be_persona_id TEXT NOT NULL, job_id TEXT NOT NULL,
    question_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ai_be_persona_questions_job ON ai_be_persona_questions(job_id, be_persona_id);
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


def link_project_for_draft(be_project_id: str, job_id: str, project_id: str, file_map: dict[str, str]) -> bool:
    """HTTP 도착 순서가 뒤집혀도 BE에서 나중에 만든 초안만 프로젝트 매핑을 바꾼다."""
    with _db() as db:
        result = db.execute(
            'INSERT OR REPLACE INTO ai_be_projects '
            'SELECT project_id, ?, ?, ? FROM ai_be_draft_jobs WHERE job_id=? AND rowid=('
            'SELECT rowid FROM ai_be_draft_jobs WHERE project_id=? '
            # submittedAt 이 없는 옛 요청은 가장 오래된 것으로 본다(SQLite·PostgreSQL 모두 NULLS LAST)
            "ORDER BY json_extract(body_json, '$.submittedAt') DESC NULLS LAST, rowid DESC LIMIT 1) AND project_id=?",
            (project_id, json.dumps(file_map), _now(), job_id, be_project_id, be_project_id),
        )
        return result.rowcount == 1


def project_for(be_project_id: str) -> tuple[str, dict[str, str]] | None:
    with _db() as db:
        row = db.execute('SELECT project_id, file_map FROM ai_be_projects WHERE be_project_id=?',
                         (str(be_project_id),)).fetchone()
    return (row['project_id'], json.loads(row['file_map'])) if row else None


def link_persona(be_persona_id, project_id: str, judge_key: str, field_code: str | None = None,
                 voice: str | None = None) -> None:
    with _db() as db:
        _link_personas(db, project_id, [(be_persona_id, judge_key, field_code, voice)])


def _link_personas(db, project_id, rows):
    db.executemany('INSERT OR REPLACE INTO ai_be_personas VALUES (?,?,?,?,?,?)',
                   [(str(pid), project_id, key, field, voice, _now()) for pid, key, field, voice in rows])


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
    """rows: (questionRef, PoC question id, BE personaId).

    이미 다른 위원에게 발급된 참조는 덮어쓰지 않는다(PR #66 재현: 커스텀 위원 999 생성 때 위원 311 참조가 999로 바뀜).
    같은 위원·같은 질문의 재등록(재전송)은 그대로 둔다."""
    with _db() as db:
        _link_questions(db, project_id, rows)


def _link_questions(db, project_id, rows):
    db.executemany(
        'INSERT INTO ai_be_questions VALUES (?,?,?,?) ON CONFLICT(question_ref) DO UPDATE SET '
        'project_id=excluded.project_id, question_id=excluded.question_id, be_persona_id=excluded.be_persona_id '
        'WHERE ai_be_questions.be_persona_id IS NULL OR ai_be_questions.be_persona_id = excluded.be_persona_id',
        [(ref, project_id, qid, str(pid) if pid is not None else None) for ref, qid, pid in rows])


def link_persona_result(job_id, attempt_no, project_id, persona_links, question_links) -> bool:
    # 새 시도 접수와 같은 DB의 쓰기 잠금을 사용한다. 순서 확인과 매핑 갱신을 함께 커밋한다.
    with _db() as db:
        db.execute('BEGIN IMMEDIATE')
        newer = db.execute('SELECT 1 FROM ai_be_persona_jobs WHERE job_id=? AND attempt_no>? LIMIT 1',
                           (job_id, attempt_no)).fetchone()
        if newer:
            return False
        _link_personas(db, project_id, persona_links)
        _link_questions(db, project_id, question_links)
        return True


def _decode_persona_question(value: str) -> dict:
    question = json.loads(value)
    question.pop('_be_attempt_no', None)
    return question


def save_persona_questions(project_id: str, be_persona_id, job_id: str, attempt_no: int, questions: list[dict]) -> None:
    """위원 설정을 반영해 새로 만든 질문(PoC 질문 형식). questionRef → question_id 로 다시 찾을 수 있게 보관한다."""
    # 기존 DB 행은 첫 시도로 본다. 후속 시도만 내부 캐시 메타데이터를 기록한다.
    cached = questions if attempt_no == 1 else [{**q, '_be_attempt_no': attempt_no} for q in questions]
    with _db() as db:
        db.executemany('INSERT OR IGNORE INTO ai_be_persona_questions VALUES (?,?,?,?,?,?)',
                       [(q['id'], project_id, str(be_persona_id), str(job_id), json.dumps(q, ensure_ascii=False), _now())
                        for q in cached])


def persona_questions(job_id: str, be_persona_id, attempt_no: int = 1) -> list[dict]:
    """같은 작업으로 이미 만든 위원 질문(재실행 때 다시 만들지 않는다)."""
    with _db() as db:
        rows = db.execute('SELECT question_json FROM ai_be_persona_questions WHERE job_id=? AND be_persona_id=? '
                          "AND COALESCE(CAST(json_extract(question_json, '$._be_attempt_no') AS INTEGER), 1)=? ORDER BY rowid",
                          (str(job_id), str(be_persona_id), attempt_no)).fetchall()
    return [_decode_persona_question(row['question_json']) for row in rows]


def persona_question(question_id: str) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT question_json FROM ai_be_persona_questions WHERE question_id=?', (question_id,)).fetchone()
    return _decode_persona_question(row['question_json']) if row else None


def question_for(question_ref: str) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT * FROM ai_be_questions WHERE question_ref=?', (question_ref,)).fetchone()
    return dict(row) if row else None
