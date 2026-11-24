"""DB storage for the agent pipeline (same SQLite file as lab_store; tables are created on first use).

  lab_document_units    원문: every parsed text unit (page / slide / paragraph) of a project's current files
  lab_document_images   이미지: one row per extracted image (bytes stay on disk next to the upload) + its summary
  lab_document_summaries 요약: RFP / PROPOSAL summary JSON (일반 API 호출 결과)
  lab_question_stats    질문 세트의 누적 지표: 판정 횟수(완료·미완료·보류), 현장 등장 횟수, 신뢰도, 사용자 지수
  lab_field_questions   현장(실제 심사)에서 나온 질문 피드백 원문과 매칭된 질문

In production these map to the `ai` schema in the BE PostgreSQL (docs/sprint-1123/02, D2·D12); the PoC keeps
them in SQLite next to lab_projects.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Iterable

from . import lab_store

_SCHEMA = '''
CREATE TABLE IF NOT EXISTS lab_document_units (
    project_id TEXT NOT NULL, file_id TEXT NOT NULL, kind TEXT NOT NULL, seq INTEGER NOT NULL,
    locator TEXT NOT NULL, section TEXT, page_no INTEGER, text TEXT NOT NULL,
    PRIMARY KEY (project_id, file_id, seq)
);
CREATE TABLE IF NOT EXISTS lab_document_images (
    project_id TEXT NOT NULL, file_id TEXT NOT NULL, kind TEXT NOT NULL, locator TEXT NOT NULL,
    page_no INTEGER, sha256 TEXT NOT NULL, mime TEXT, width INTEGER, height INTEGER, bytes INTEGER,
    stored_path TEXT, summary_json TEXT, model TEXT, status TEXT NOT NULL DEFAULT 'OK',
    PRIMARY KEY (project_id, file_id, locator)
);
CREATE TABLE IF NOT EXISTS lab_document_summaries (
    project_id TEXT NOT NULL, kind TEXT NOT NULL, file_id TEXT, summary_json TEXT NOT NULL, model TEXT,
    updated_at TEXT NOT NULL, PRIMARY KEY (project_id, kind)
);
CREATE TABLE IF NOT EXISTS lab_question_stats (
    project_id TEXT NOT NULL, question_id TEXT NOT NULL, question_text TEXT NOT NULL DEFAULT '',
    asked INTEGER NOT NULL DEFAULT 0, complete INTEGER NOT NULL DEFAULT 0, incomplete INTEGER NOT NULL DEFAULT 0,
    hold INTEGER NOT NULL DEFAULT 0, field_hits INTEGER NOT NULL DEFAULT 0, last_status TEXT,
    last_round_id TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (project_id, question_id)
);
CREATE TABLE IF NOT EXISTS lab_field_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, text TEXT NOT NULL,
    matched_question_id TEXT, score REAL, source TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS lab_field_questions_project ON lab_field_questions(project_id);
'''


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _db():
    db = lab_store._connect()
    db.executescript(_SCHEMA)
    return db


# ---------------------------------------------------------------- 원문 · 이미지 · 요약

def replace_units(project_id: str, file_id: str, kind: str, units: Iterable[Any]) -> int:
    """Store one file's parsed text units (documents.DocumentUnit), replacing the file's previous rows."""
    rows = [(project_id, file_id, kind, seq, unit.locator, unit.section, unit.page_no, unit.text)
            for seq, unit in enumerate(units, 1) if (unit.text or '').strip()]
    with _db() as db:
        db.execute('DELETE FROM lab_document_units WHERE project_id=? AND file_id=?', (project_id, file_id))
        db.executemany('INSERT INTO lab_document_units VALUES (?,?,?,?,?,?,?,?)', rows)
    return len(rows)


def list_units(project_id: str, kind: str | None = None) -> list[dict]:
    query, args = 'SELECT * FROM lab_document_units WHERE project_id=?', [project_id]
    if kind:
        query, args = query + ' AND kind=?', args + [kind]
    with _db() as db:
        return [dict(row) for row in db.execute(query + ' ORDER BY kind, file_id, seq', args)]


def upsert_image(project_id: str, file_id: str, kind: str, *, locator: str, page_no: int | None, sha256: str,
                 mime: str, width: int | None, height: int | None, size: int, stored_path: str | None,
                 summary: dict | None, model: str | None, status: str) -> None:
    with _db() as db:
        db.execute('INSERT OR REPLACE INTO lab_document_images VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (project_id, file_id, kind, locator, page_no, sha256, mime, width, height, size, stored_path,
                    json.dumps(summary, ensure_ascii=False) if summary is not None else None, model, status))


def delete_file_rows(project_id: str, file_id: str) -> None:
    with _db() as db:
        db.execute('DELETE FROM lab_document_units WHERE project_id=? AND file_id=?', (project_id, file_id))
        db.execute('DELETE FROM lab_document_images WHERE project_id=? AND file_id=?', (project_id, file_id))


def list_images(project_id: str) -> list[dict]:
    with _db() as db:
        rows = [dict(row) for row in db.execute(
            'SELECT * FROM lab_document_images WHERE project_id=? ORDER BY kind, file_id, page_no, locator', (project_id,))]
    for row in rows:
        row['summary'] = json.loads(row.pop('summary_json')) if row.get('summary_json') else None
    return rows


def save_summary(project_id: str, kind: str, file_id: str | None, summary: dict, model: str | None) -> None:
    with _db() as db:
        db.execute('INSERT OR REPLACE INTO lab_document_summaries VALUES (?,?,?,?,?,?)',
                   (project_id, kind, file_id, json.dumps(summary, ensure_ascii=False), model, _now()))


def get_summaries(project_id: str) -> dict[str, dict]:
    with _db() as db:
        rows = db.execute('SELECT kind, file_id, summary_json, model, updated_at FROM lab_document_summaries '
                          'WHERE project_id=?', (project_id,)).fetchall()
    return {row['kind']: {**json.loads(row['summary_json']), '_meta': {
        'file_id': row['file_id'], 'model': row['model'], 'updated_at': row['updated_at']}} for row in rows}


# ---------------------------------------------------------------- 질문 세트 누적 지표

def question_stats(project_id: str) -> dict[str, dict]:
    with _db() as db:
        return {row['question_id']: dict(row) for row in db.execute(
            'SELECT * FROM lab_question_stats WHERE project_id=?', (project_id,))}


_STATUS_COLUMN = {'complete': 'complete', 'incomplete': 'incomplete', 'hold': 'hold', 'unclassified': 'hold'}


def record_judgment(project_id: str, question_id: str, question_text: str, status: str, round_id: str | None) -> dict:
    """One judged answer: asked += 1 and the status counter += 1. Returns the updated row."""
    column = _STATUS_COLUMN.get(status)
    with _db() as db:
        db.execute('INSERT OR IGNORE INTO lab_question_stats (project_id, question_id, question_text, updated_at) '
                   'VALUES (?,?,?,?)', (project_id, question_id, question_text[:1000], _now()))
        db.execute(f'UPDATE lab_question_stats SET asked = asked + 1'
                   f'{f", {column} = {column} + 1" if column else ""}, last_status=?, last_round_id=?, updated_at=? '
                   f'WHERE project_id=? AND question_id=?',
                   (status, round_id, _now(), project_id, question_id))
        return dict(db.execute('SELECT * FROM lab_question_stats WHERE project_id=? AND question_id=?',
                               (project_id, question_id)).fetchone())


def add_field_hit(project_id: str, question_id: str, question_text: str) -> None:
    with _db() as db:
        db.execute('INSERT OR IGNORE INTO lab_question_stats (project_id, question_id, question_text, updated_at) '
                   'VALUES (?,?,?,?)', (project_id, question_id, question_text[:1000], _now()))
        db.execute('UPDATE lab_question_stats SET field_hits = field_hits + 1, updated_at=? '
                   'WHERE project_id=? AND question_id=?', (_now(), project_id, question_id))


def add_field_question(project_id: str, text: str, matched_question_id: str | None, score: float | None,
                       source: str | None) -> None:
    with _db() as db:
        db.execute('INSERT INTO lab_field_questions (project_id, text, matched_question_id, score, source, created_at) '
                   'VALUES (?,?,?,?,?,?)', (project_id, text[:2000], matched_question_id, score, source, _now()))


def list_field_questions(project_id: str) -> list[dict]:
    with _db() as db:
        return [dict(row) for row in db.execute(
            'SELECT * FROM lab_field_questions WHERE project_id=? ORDER BY id', (project_id,))]


def purge_project(project_id: str) -> None:
    with _db() as db:
        for table in ('lab_document_units', 'lab_document_images', 'lab_document_summaries', 'lab_question_stats',
                      'lab_field_questions'):
            db.execute(f'DELETE FROM {table} WHERE project_id=?', (project_id,))
