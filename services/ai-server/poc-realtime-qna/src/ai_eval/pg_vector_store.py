"""PostgreSQL + pgvector 벡터 저장소 (`PTSSAM_VECTOR_BACKEND=pgvector`).

LocalVectorStore / MariaDBVectorStore 와 같은 인터페이스(upsert · upsert_many · query · count)다.
검색은 한 namespace 안의 정확 코사인 검색(인덱스 없음, 결정 D2-1)이다.

테이블(팀 DDL 리뷰 합의, migrations/postgres/037_ai_schema.sql)
  ai.question_vectors      kind=QUESTION. PK (namespace, vector_id), embedding vector(1024),
                           project_id BIGINT(BE 프로젝트 id. PoC 문자열 id면 NULL), session_id, model_id,
                           metadata JSONB(객체만). 회차 동적 질문 namespace = q:{roundId}.
  ai.lab_document_vectors  kind=DOCUMENT. 같은 모양. BE 연동 경로(PTSSAM_EVIDENCE_SOURCE=be)는 근거를
                           BE public.project_file_chunks 에서 찾으므로 비어 있고, AI Lab 단독 실행(제안서 업로드)만 쓴다.
                           ai.document_chunks 는 만들지 않는다.

환경 변수: PTSSAM_PG_DSN(필수), PTSSAM_PG_SCHEMA(기본 ai).
점수: score = 1 - (embedding <=> query) (코사인 거리). 정렬은 (거리, vector_id) — LocalVectorStore 와 같은 순서.
필터: metadata -> key = 값(JSON 타입까지 같아야 맞음, LocalVectorStore 와 같은 의미).
"""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from typing import Any, Sequence

from . import dbconn
from .embeddings import normalize_vector

VECTOR_DIMENSIONS = 1024
TABLES = {'QUESTION': 'question_vectors', 'DOCUMENT': 'lab_document_vectors'}
_FILTER_KEY = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,63}$')
_ready: set[tuple[str, str]] = set()
_ready_lock = threading.Lock()


from .mariadb_vector_store import VectorStoreConfigurationError  # noqa: E402  같은 예외를 쓴다


def table_ddl(schema: str = 'ai') -> str:
    """두 벡터 테이블의 DDL(멱등). 037 마이그레이션과 같은 내용."""
    parts = ['CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;', f'CREATE SCHEMA IF NOT EXISTS "{schema}";']
    for table in TABLES.values():
        parts.append(f'''CREATE TABLE IF NOT EXISTS "{schema}".{table} (
    namespace   TEXT        NOT NULL,
    vector_id   TEXT        NOT NULL,
    project_id  BIGINT,
    session_id  TEXT,
    model_id    TEXT        NOT NULL,
    embedding   vector({VECTOR_DIMENSIONS}) NOT NULL,
    metadata    JSONB       NOT NULL DEFAULT '{{}}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (namespace, vector_id)
);
CREATE INDEX IF NOT EXISTS {table}_project ON "{schema}".{table} (project_id);
CREATE INDEX IF NOT EXISTS {table}_session ON "{schema}".{table} (session_id);''')
    return '\n'.join(parts)


def _be_project_id(project_id) -> int | None:
    text = str(project_id).strip() if project_id is not None else ''
    return int(text) if text.isdigit() else None


@contextmanager
def connect(schema: str | None = None):
    """dbconn 연결 풀의 psycopg 연결 하나. 블록이 끝나면 커밋(예외면 롤백)하고 풀에 돌려준다."""
    import psycopg
    schema = schema or dbconn.base_schema()
    try:
        dsn = dbconn.pg_dsn()
    except dbconn.DbConfigurationError as exc:
        raise VectorStoreConfigurationError('PTSSAM_VECTOR_BACKEND=pgvector 이지만 PTSSAM_PG_DSN 이 없습니다.') from exc
    try:
        conn = dbconn._acquire(dsn, schema)
    except psycopg.OperationalError as exc:
        raise VectorStoreConfigurationError('PostgreSQL 벡터 DB에 연결하지 못했습니다(PTSSAM_PG_DSN 확인).') from exc
    try:   # 풀 연결은 autocommit 이다. 블록 전체를 한 트랜잭션으로 묶는다.
        key = (dsn, schema)
        if key not in _ready:
            with _ready_lock:
                if key not in _ready:
                    with conn.transaction():
                        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (f'ptssam-ddl:{schema}',))
                        conn.execute(table_ddl(schema))
                    _ready.add(key)
        with conn.transaction():
            yield conn
    finally:
        dbconn._release(dsn, schema, conn)


class PgVectorStore:
    def __init__(self, *, namespace: str, model_id: str, dimensions: int, kind: str = 'DOCUMENT',
                 project_id: str | None = None, session_id: str | None = None, schema: str | None = None):
        if not namespace.strip() or not model_id.strip() or dimensions <= 0:
            raise ValueError('namespace, model and positive dimensions required')
        if dimensions != VECTOR_DIMENSIONS:
            raise ValueError(f'pgvector tables are vector({VECTOR_DIMENSIONS}); got dimensions={dimensions}')
        kind = (kind or 'DOCUMENT').upper()
        if kind not in TABLES:
            raise ValueError(f'kind must be one of {tuple(TABLES)}')
        self.namespace, self.model_id, self.dimensions = namespace, model_id, dimensions
        self.kind, self.project_id, self.session_id = kind, project_id, session_id
        self.schema = schema or dbconn.base_schema()
        self._table = f'"{self.schema}".{TABLES[kind]}'
        with connect(self.schema):   # 설정·연결·DDL 확인을 생성 시점에 한다(MariaDB 저장소와 같음)
            pass

    def _connect(self):
        return connect(self.schema)

    def _vector_text(self, vector: Sequence[float]) -> str:
        if len(vector) != self.dimensions:
            raise ValueError('vector dimension does not match namespace')
        return json.dumps(list(normalize_vector(vector)), allow_nan=False)

    def upsert(self, *, vector_id: str, vector: Sequence[float], metadata: dict[str, Any]) -> None:
        self.upsert_many([(vector_id, vector, metadata)])

    def upsert_many(self, rows: Sequence[tuple[str, Sequence[float], dict[str, Any]]]) -> None:
        if not rows:
            return
        values = []
        for vector_id, vector, metadata in rows:
            if not vector_id.strip() or not isinstance(metadata, dict):
                raise ValueError('vector_id and metadata object are required')
            values.append((self.namespace, vector_id, _be_project_id(self.project_id), self.session_id, self.model_id,
                           self._vector_text(vector), json.dumps(metadata, ensure_ascii=False, allow_nan=False)))
        with self._connect() as db, db.cursor() as cur:
            cur.executemany(f'''INSERT INTO {self._table}
                (namespace, vector_id, project_id, session_id, model_id, embedding, metadata)
                VALUES (%s, %s, %s, %s, %s, %s::vector, %s::jsonb)
                ON CONFLICT (namespace, vector_id) DO UPDATE SET embedding=EXCLUDED.embedding,
                    metadata=EXCLUDED.metadata, model_id=EXCLUDED.model_id, project_id=EXCLUDED.project_id,
                    session_id=EXCLUDED.session_id, updated_at=now()''', values)

    def count(self) -> int:
        with self._connect() as db:
            return int(db.execute(f'SELECT COUNT(*) FROM {self._table} WHERE namespace=%s AND model_id=%s',
                                  (self.namespace, self.model_id)).fetchone()[0])

    def query(self, *, vector: Sequence[float], filters: dict[str, Any], limit: int) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000 or not isinstance(filters, dict):
            raise ValueError('invalid limit or filters')
        clauses, params = ['namespace=%s', 'model_id=%s'], [self.namespace, self.model_id]
        for key, value in filters.items():
            if not _FILTER_KEY.match(key):
                raise ValueError(f'invalid filter key: {key}')
            clauses.append('metadata -> %s = %s::jsonb')
            params += [key, json.dumps(value, ensure_ascii=False)]
        target = self._vector_text(vector)
        with self._connect() as db:
            rows = db.execute(f'''SELECT vector_id, metadata, embedding <=> %s::vector AS distance
                FROM {self._table} WHERE {' AND '.join(clauses)}
                ORDER BY distance, vector_id LIMIT %s''', [target, *params, limit]).fetchall()
        return [{'vector_id': vector_id, 'score': max(-1.0, min(1.0, 1.0 - float(distance))),
                 'metadata': metadata if isinstance(metadata, dict) else json.loads(metadata)}
                for vector_id, metadata, distance in rows]


def delete_vectors(*, namespaces: Sequence[str] = (), like_patterns: Sequence[str] = (),
                   project_id: str | None = None, session_id: str | None = None, schema: str | None = None) -> int:
    """namespace 일치 OR namespace LIKE(역슬래시 이스케이프) OR project_id(BE 숫자 id일 때) OR session_id 인 행을 두 테이블에서 지운다."""
    clauses, params = [], []
    clauses += ['namespace=%s'] * len(namespaces)
    params += list(namespaces)
    clauses += ["namespace LIKE %s ESCAPE '\\'"] * len(like_patterns)
    params += list(like_patterns)
    be_project = _be_project_id(project_id)
    if be_project is not None:
        clauses.append('project_id=%s')
        params.append(be_project)
    if session_id:
        clauses.append('session_id=%s')
        params.append(session_id)
    if not clauses:
        return 0
    schema = schema or dbconn.base_schema()
    deleted = 0
    with connect(schema) as db:
        for table in TABLES.values():
            deleted += db.execute(f'DELETE FROM "{schema}".{table} WHERE {" OR ".join(clauses)}', params).rowcount
    return deleted


def counts_by_kind(schema: str | None = None) -> dict[str, int]:
    schema = schema or dbconn.base_schema()
    with connect(schema) as db:
        return {kind: int(db.execute(f'SELECT COUNT(*) FROM "{schema}".{table}').fetchone()[0])
                for kind, table in TABLES.items()}
