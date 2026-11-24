"""PostgreSQL `ai.*` 어댑터 — interfaces.DocStore 구현 (J-01, 계약 v1.1 2장·3장).

doc_store.py(SQLite 참고 구현)와 메서드 13개의 이름·인자·반환 모양을 맞춘다. PTSSAM_DOC_STORE=postgres 이면
interfaces.open_doc_store()가 이 클래스를 연다. 테이블은 contracts/ai_schema_v1_1.sql(BE 마이그레이션 소유)이고,
이 코드는 테이블을 만들지 않는다(AI 계정은 ai 스키마 읽기·쓰기만).

키 대응(계약 v1.1 2장): 파이프라인은 PoC 키로 부르고, 이 어댑터가 IdMap으로 Postgres 키로 바꾼다.
  PoC project_id(문자열)  → BE projects.id (BIGINT)
  PoC file_id(문자열)     → BE project_files.id (BIGINT)
  PoC question_id         → question_ref (UUID, = BE questions.ai_question_ref)
  PoC round_id            → last_session_id (BE sessions.id, 없으면 NULL)
반환값은 다시 PoC 키로 돌려서 SQLite 구현과 같은 모양(dict 키 이름 포함)을 낸다.

환경 변수
  PTSSAM_PG_DSN   libpq 연결 문자열 또는 URL (예: postgresql://ai_worker:***@host:5432/ptssam). 필수.

SQLite 구현과 다른 점(스키마 제약 때문)
  - kind는 BE enum project_file_type(RFP·PROPOSAL·EXPECTED_QA·ADDITIONAL)로 저장한다. PoC의 PRESENTATION은 ADDITIONAL로
    매핑하고(박준형 11/24 답 8번) 돌려줄 때도 ADDITIONAL로 나온다. 그 밖의 값은 ValueError.
  - last_status는 complete·incomplete·hold·unclassified만 저장하고, 그 밖의 값은 NULL로 둔다(CHECK 제약).
  - add_field_question의 matched_question_id를 question_ref로 못 바꾸면 NULL로 저장하고 경고 로그를 남긴다.
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Protocol

logger = logging.getLogger('ptssam.pg_doc_store')

BE_FILE_KINDS = ('RFP', 'PROPOSAL', 'EXPECTED_QA', 'ADDITIONAL')
KIND_TO_BE = {'PRESENTATION': 'ADDITIONAL'}      # PoC 전용 종류 → BE enum
_STATUS_COLUMN = {'complete': 'complete', 'incomplete': 'incomplete', 'hold': 'hold', 'unclassified': 'hold'}
_LAST_STATUS = frozenset(('complete', 'incomplete', 'hold', 'unclassified'))
_PURGE_TABLES = ('ai.document_units', 'ai.document_images', 'ai.document_summaries', 'ai.question_stats',
                 'ai.field_questions')


class PgDocStoreConfigurationError(RuntimeError):
    pass


def _iso(value) -> str | None:
    """timestamptz → SQLite 구현과 같은 'YYYY-MM-DDTHH:MM:SSZ' 문자열."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return str(value)


def _kind(kind: str) -> str:
    kind = KIND_TO_BE.get(kind, kind)
    if kind not in BE_FILE_KINDS:
        raise ValueError(f'kind {kind!r} is not a BE project_file_type {BE_FILE_KINDS}')
    return kind


def _bigint(value) -> int | None:
    text = str(value).strip()
    return int(text) if text.isdigit() else None


# ---------------------------------------------------------------- id 대응

class IdMap(Protocol):
    def project(self, project_id: str) -> int: ...
    def file(self, project_id: str, file_id: str) -> int: ...
    def file_back(self, project_id: str, be_file_id: int) -> str: ...
    def question_ref(self, project_id: str, question_id: str) -> str: ...
    def question_back(self, project_id: str, question_ref: str) -> str: ...
    def session(self, round_id: str | None) -> int | None: ...
    def round_back(self, be_session_id: int | None) -> str | None: ...


class RegistryIdMap:
    """be_registry(ai_be_* 테이블)로 PoC 키 ↔ BE 키를 바꾼다. 숫자 문자열은 이미 BE id로 보고 그대로 쓴다."""

    @staticmethod
    def _query(sql: str, args: tuple):
        from . import be_registry
        with be_registry._db() as db:
            return db.execute(sql, args).fetchone()

    def project(self, project_id: str) -> int:
        direct = _bigint(project_id)
        if direct is not None:
            return direct
        row = self._query('SELECT be_project_id FROM ai_be_projects WHERE project_id=?', (project_id,))
        if row is None or _bigint(row['be_project_id']) is None:
            raise LookupError(f'no BE project linked to PoC project {project_id!r}')
        return int(row['be_project_id'])

    def _file_map(self, project_id: str) -> dict[str, str]:
        import json
        row = self._query('SELECT file_map FROM ai_be_projects WHERE project_id=?', (project_id,))
        return json.loads(row['file_map']) if row else {}

    def file(self, project_id: str, file_id: str) -> int:
        direct = _bigint(file_id)
        if direct is not None:
            return direct
        for be_file_id, poc_file_id in self._file_map(project_id).items():   # file_map: BE fileId → PoC file id
            if poc_file_id == file_id and _bigint(be_file_id) is not None:
                return int(be_file_id)
        raise LookupError(f'no BE file linked to PoC file {file_id!r} (project {project_id!r})')

    def file_back(self, project_id: str, be_file_id: int) -> str:
        return self._file_map(project_id).get(str(be_file_id), str(be_file_id))

    def question_ref(self, project_id: str, question_id: str) -> str:
        try:
            return str(uuid.UUID(str(question_id)))
        except ValueError:
            pass
        row = self._query('SELECT question_ref FROM ai_be_questions WHERE project_id=? AND question_id=?',
                          (project_id, question_id))
        if row is None:
            raise LookupError(f'no questionRef linked to PoC question {question_id!r} (project {project_id!r})')
        return str(uuid.UUID(row['question_ref']))

    def question_back(self, project_id: str, question_ref: str) -> str:
        row = self._query('SELECT question_id FROM ai_be_questions WHERE question_ref=?', (str(question_ref),))
        return row['question_id'] if row else str(question_ref)

    def session(self, round_id: str | None) -> int | None:
        if not round_id:
            return None
        direct = _bigint(round_id)
        if direct is not None:
            return direct
        row = self._query('SELECT be_session_id FROM ai_be_sessions WHERE round_id=?', (round_id,))
        return _bigint(row['be_session_id']) if row else None

    def round_back(self, be_session_id: int | None) -> str | None:
        if be_session_id is None:
            return None
        row = self._query('SELECT round_id FROM ai_be_sessions WHERE be_session_id=?', (str(be_session_id),))
        return row['round_id'] if row else str(be_session_id)


# ---------------------------------------------------------------- store

class PgDocStore:
    """interfaces.DocStore 의 PostgreSQL 구현. 호출마다 연결을 열고 한 트랜잭션으로 끝낸다(SQLite 구현과 같은 방식)."""

    def __init__(self, dsn: str | None = None, *, ids: IdMap | None = None):
        self.dsn = (dsn if dsn is not None else os.environ.get('PTSSAM_PG_DSN', '')).strip()
        if not self.dsn:
            raise PgDocStoreConfigurationError('PTSSAM_DOC_STORE=postgres 이지만 PTSSAM_PG_DSN 이 없습니다.')
        self.ids: IdMap = ids or RegistryIdMap()

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5)

    @staticmethod
    def _json(value):
        from psycopg.types.json import Jsonb
        return Jsonb(value) if value is not None else None

    # ------------------------------------------------------------ 원문 · 이미지 · 요약

    def replace_units(self, project_id: str, file_id: str, kind: str, units: Iterable[Any]) -> int:
        pid, fid, kind = self.ids.project(project_id), self.ids.file(project_id, file_id), _kind(kind)
        rows = [(pid, fid, kind, seq, unit.locator, unit.section, unit.page_no, unit.text)
                for seq, unit in enumerate(units, 1) if (unit.text or '').strip()]
        with self._connect() as db, db.cursor() as cur:
            cur.execute('DELETE FROM ai.document_units WHERE project_id=%s AND file_id=%s', (pid, fid))
            if rows:
                cur.executemany('INSERT INTO ai.document_units (project_id, file_id, kind, seq, locator, section, '
                                'page_no, text) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)', rows)
        return len(rows)

    def list_units(self, project_id: str, kind: str | None = None) -> list[dict]:
        if kind is not None:
            kind = KIND_TO_BE.get(kind, kind)
            if kind not in BE_FILE_KINDS:
                return []
        pid = self.ids.project(project_id)
        query, args = ('SELECT file_id, kind::text AS kind, seq, locator, section, page_no, text '
                       'FROM ai.document_units WHERE project_id=%s'), [pid]
        if kind:
            query, args = query + ' AND kind=%s', args + [kind]
        with self._connect() as db:
            rows = db.execute(query + ' ORDER BY kind::text, file_id, seq', args).fetchall()
        files: dict[int, str] = {}
        return [{'project_id': project_id,
                 'file_id': files.setdefault(row['file_id'], self.ids.file_back(project_id, row['file_id'])),
                 **{key: row[key] for key in ('kind', 'seq', 'locator', 'section', 'page_no', 'text')}}
                for row in rows]

    def upsert_image(self, project_id: str, file_id: str, kind: str, *, locator: str, page_no: int | None,
                     sha256: str, mime: str, width: int | None, height: int | None, size: int,
                     stored_path: str | None, summary: dict | None, model: str | None, status: str) -> None:
        pid, fid, kind = self.ids.project(project_id), self.ids.file(project_id, file_id), _kind(kind)
        with self._connect() as db:
            db.execute('''INSERT INTO ai.document_images (project_id, file_id, kind, locator, page_no, sha256, mime,
                              width, height, bytes, stored_path, summary, model, status)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                          ON CONFLICT (project_id, file_id, locator) DO UPDATE SET
                              kind=EXCLUDED.kind, page_no=EXCLUDED.page_no, sha256=EXCLUDED.sha256,
                              mime=EXCLUDED.mime, width=EXCLUDED.width, height=EXCLUDED.height,
                              bytes=EXCLUDED.bytes, stored_path=EXCLUDED.stored_path, summary=EXCLUDED.summary,
                              model=EXCLUDED.model, status=EXCLUDED.status''',
                       (pid, fid, kind, locator, page_no, sha256, mime, width, height, size, stored_path,
                        self._json(summary), model, status))

    def delete_file_rows(self, project_id: str, file_id: str) -> None:
        pid, fid = self.ids.project(project_id), self.ids.file(project_id, file_id)
        with self._connect() as db, db.cursor() as cur:
            cur.execute('DELETE FROM ai.document_units WHERE project_id=%s AND file_id=%s', (pid, fid))
            cur.execute('DELETE FROM ai.document_images WHERE project_id=%s AND file_id=%s', (pid, fid))

    def list_images(self, project_id: str) -> list[dict]:
        pid = self.ids.project(project_id)
        with self._connect() as db:
            rows = db.execute('''SELECT file_id, kind::text AS kind, locator, page_no, sha256, mime, width, height,
                                        bytes, stored_path, summary, model, status
                                 FROM ai.document_images WHERE project_id=%s
                                 ORDER BY kind::text, file_id, page_no NULLS FIRST, locator''', (pid,)).fetchall()
        files: dict[int, str] = {}
        return [{**row, 'project_id': project_id,
                 'file_id': files.setdefault(row['file_id'], self.ids.file_back(project_id, row['file_id']))}
                for row in rows]

    def save_summary(self, project_id: str, kind: str, file_id: str | None, summary: dict, model: str | None) -> None:
        pid, kind = self.ids.project(project_id), _kind(kind)
        fid = self.ids.file(project_id, file_id) if file_id is not None else None
        with self._connect() as db:
            db.execute('''INSERT INTO ai.document_summaries (project_id, kind, file_id, summary, model, updated_at)
                          VALUES (%s,%s,%s,%s,%s, now())
                          ON CONFLICT (project_id, kind) DO UPDATE SET file_id=EXCLUDED.file_id,
                              summary=EXCLUDED.summary, model=EXCLUDED.model, updated_at=EXCLUDED.updated_at''',
                       (pid, kind, fid, self._json(summary), model))

    def get_summaries(self, project_id: str) -> dict[str, dict]:
        pid = self.ids.project(project_id)
        with self._connect() as db:
            rows = db.execute('SELECT kind::text AS kind, file_id, summary, model, updated_at '
                              'FROM ai.document_summaries WHERE project_id=%s', (pid,)).fetchall()
        return {row['kind']: {**row['summary'], '_meta': {
            'file_id': self.ids.file_back(project_id, row['file_id']) if row['file_id'] is not None else None,
            'model': row['model'], 'updated_at': _iso(row['updated_at'])}} for row in rows}

    # ------------------------------------------------------------ 질문 세트 누적 지표

    def _stats_row(self, project_id: str, row: dict) -> dict:
        return {'project_id': project_id, 'question_id': self.ids.question_back(project_id, str(row['question_ref'])),
                'question_text': row['question_text'], 'asked': row['asked'], 'complete': row['complete'],
                'incomplete': row['incomplete'], 'hold': row['hold'], 'field_hits': row['field_hits'],
                'last_status': row['last_status'], 'last_round_id': self.ids.round_back(row['last_session_id']),
                'updated_at': _iso(row['updated_at'])}

    def question_stats(self, project_id: str) -> dict[str, dict]:
        pid = self.ids.project(project_id)
        with self._connect() as db:
            rows = db.execute('SELECT * FROM ai.question_stats WHERE project_id=%s', (pid,)).fetchall()
        return {item['question_id']: item for item in (self._stats_row(project_id, row) for row in rows)}

    def record_judgment(self, project_id: str, question_id: str, question_text: str, status: str,
                        round_id: str | None) -> dict:
        """One judged answer: asked += 1 and the status counter += 1. Returns the updated row."""
        pid, ref = self.ids.project(project_id), self.ids.question_ref(project_id, question_id)
        column = _STATUS_COLUMN.get(status)
        last_status = status if status in _LAST_STATUS else None
        counters = ['asked'] + ([column] if column else [])
        insert_cols = ', '.join(counters)
        insert_vals = ', '.join('1' for _ in counters)
        updates = ', '.join(f'{c} = ai.question_stats.{c} + 1' for c in counters)
        with self._connect() as db:
            row = db.execute(f'''INSERT INTO ai.question_stats (project_id, question_ref, question_text, {insert_cols},
                                     last_status, last_session_id, updated_at)
                                 VALUES (%s, %s, %s, {insert_vals}, %s, %s, now())
                                 ON CONFLICT (project_id, question_ref) DO UPDATE SET {updates},
                                     last_status=EXCLUDED.last_status, last_session_id=EXCLUDED.last_session_id,
                                     updated_at=EXCLUDED.updated_at
                                 RETURNING *''',
                             (pid, ref, (question_text or '')[:1000], last_status, self.ids.session(round_id))
                             ).fetchone()
        return self._stats_row(project_id, row)

    def add_field_hit(self, project_id: str, question_id: str, question_text: str) -> None:
        pid, ref = self.ids.project(project_id), self.ids.question_ref(project_id, question_id)
        with self._connect() as db:
            db.execute('''INSERT INTO ai.question_stats (project_id, question_ref, question_text, field_hits, updated_at)
                          VALUES (%s, %s, %s, 1, now())
                          ON CONFLICT (project_id, question_ref) DO UPDATE SET
                              field_hits = ai.question_stats.field_hits + 1, updated_at = EXCLUDED.updated_at''',
                       (pid, ref, (question_text or '')[:1000]))

    def add_field_question(self, project_id: str, text: str, matched_question_id: str | None, score: float | None,
                           source: str | None) -> None:
        pid, ref = self.ids.project(project_id), None
        if matched_question_id is not None:
            try:
                ref = self.ids.question_ref(project_id, matched_question_id)
            except LookupError:
                logger.warning('field question match %r has no questionRef; stored without match',
                               matched_question_id)
        with self._connect() as db:
            db.execute('INSERT INTO ai.field_questions (project_id, text, matched_question_ref, score, source) '
                       'VALUES (%s,%s,%s,%s,%s)', (pid, (text or '')[:2000], ref, score, (source or None) and source[:128]))

    def list_field_questions(self, project_id: str) -> list[dict]:
        pid = self.ids.project(project_id)
        with self._connect() as db:
            rows = db.execute('SELECT id, text, matched_question_ref, score, source, created_at '
                              'FROM ai.field_questions WHERE project_id=%s ORDER BY id', (pid,)).fetchall()
        return [{'id': row['id'], 'project_id': project_id, 'text': row['text'],
                 'matched_question_id': (self.ids.question_back(project_id, str(row['matched_question_ref']))
                                         if row['matched_question_ref'] is not None else None),
                 'score': row['score'], 'source': row['source'], 'created_at': _iso(row['created_at'])}
                for row in rows]

    def purge_project(self, project_id: str) -> None:
        pid = self.ids.project(project_id)
        with self._connect() as db, db.cursor() as cur:
            for table in _PURGE_TABLES:
                cur.execute(f'DELETE FROM {table} WHERE project_id=%s', (pid,))
