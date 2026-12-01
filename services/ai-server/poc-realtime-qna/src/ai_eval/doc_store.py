"""Storage for the agent pipeline.

lab SQLite (same file as lab_store; tables are created on first use) — 크고 다시 만들 수 있는 원문:
  lab_document_units    원문: every parsed text unit (page / slide / paragraph) of a project's current files
  lab_document_images   이미지: one row per extracted image (bytes stay on disk next to the upload) + its summary

ai_records (ai_state 문서, PTSSAM_STATE_BACKEND=be 이면 BE → RDS ai_states, PTSD-254) — 작고 다시 만들 수 없는 기록:
  doc_summaries         요약: RFP / PROPOSAL summary JSON (일반 API 호출 결과)            key project:kind
  question_stats        질문 세트의 누적 지표: 판정 횟수(완료·미완료·보류), 현장 등장 횟수   key project:question
  field_questions       현장(실제 심사)에서 나온 질문 피드백 원문과 매칭된 질문            key project:seq
모두 tag = project id 라서 제안 하나의 행을 목록으로 읽고 지울 수 있다.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Iterable

from . import lab_store
from .ai_records import Table, key, now_seq

SUMMARIES = Table('doc_summaries', tag_of=lambda row: row['project_id'])
QUESTION_STATS = Table('question_stats', tag_of=lambda row: row['project_id'])
FIELD_QUESTIONS = Table('field_questions', tag_of=lambda row: row['project_id'])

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
    SUMMARIES.put(key(project_id, kind), {'project_id': project_id, 'kind': kind, 'file_id': file_id,
                                          'summary': summary, 'model': model, 'updated_at': _now()})


def get_summaries(project_id: str) -> dict[str, dict]:
    rows = [row for row in SUMMARIES.list(tag=project_id) if row['project_id'] == project_id]
    return {row['kind']: {**row['summary'], '_meta': {
        'file_id': row['file_id'], 'model': row['model'], 'updated_at': row['updated_at']}} for row in rows}


# ---------------------------------------------------------------- 질문 세트 누적 지표

def question_stats(project_id: str) -> dict[str, dict]:
    return {row['question_id']: row for row in QUESTION_STATS.list(tag=project_id) if row['project_id'] == project_id}


_STATUS_COLUMN = {'complete': 'complete', 'incomplete': 'incomplete', 'hold': 'hold', 'unclassified': 'hold'}
_COUNTERS = ('asked', 'complete', 'incomplete', 'hold', 'field_hits')


def _stats_row(row: dict | None, project_id: str, question_id: str, question_text: str) -> dict:
    if row is not None:
        return dict(row)
    return {'project_id': project_id, 'question_id': question_id, 'question_text': question_text[:1000],
            **{name: 0 for name in _COUNTERS}, 'last_status': None, 'last_round_id': None, 'updated_at': _now()}


def record_judgment(project_id: str, question_id: str, question_text: str, status: str, round_id: str | None) -> dict:
    """One judged answer: asked += 1 and the status counter += 1. Returns the updated row."""
    column = _STATUS_COLUMN.get(status)

    def change(row):
        row = _stats_row(row, project_id, question_id, question_text)
        row['asked'] += 1
        if column:
            row[column] += 1
        row.update(last_status=status, last_round_id=round_id, updated_at=_now())
        return row
    return QUESTION_STATS.update(key(project_id, question_id), change)


def add_field_hit(project_id: str, question_id: str, question_text: str) -> None:
    def change(row):
        row = _stats_row(row, project_id, question_id, question_text)
        row.update(field_hits=row['field_hits'] + 1, updated_at=_now())
        return row
    QUESTION_STATS.update(key(project_id, question_id), change)


def add_field_question(project_id: str, text: str, matched_question_id: str | None, score: float | None,
                       source: str | None) -> None:
    seq = now_seq()
    FIELD_QUESTIONS.insert(key(project_id, seq), {
        'id': seq, 'project_id': project_id, 'text': text[:2000], 'matched_question_id': matched_question_id,
        'score': score, 'source': source, 'created_at': _now()})


def list_field_questions(project_id: str) -> list[dict]:
    rows = [row for row in FIELD_QUESTIONS.list(tag=project_id) if row['project_id'] == project_id]
    return sorted(rows, key=lambda row: row['id'])


def purge_project(project_id: str) -> None:
    with _db() as db:
        for table in ('lab_document_units', 'lab_document_images'):
            db.execute(f'DELETE FROM {table} WHERE project_id=?', (project_id,))
    for table, key_of in ((SUMMARIES, lambda r: key(project_id, r['kind'])),
                          (QUESTION_STATS, lambda r: key(project_id, r['question_id'])),
                          (FIELD_QUESTIONS, lambda r: key(project_id, r['id']))):
        for row in table.list(tag=project_id):
            if row['project_id'] == project_id:
                table.delete(key_of(row))
