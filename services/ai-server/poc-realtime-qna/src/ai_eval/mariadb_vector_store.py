"""MariaDB (11.7+) VECTOR-backed store for document evidence and question embeddings.

Same interface as LocalVectorStore (upsert / query / count) so callers can switch backends via
``open_vector_store``. Search is an exact cosine scan inside one namespace: namespaces are small
(one upload's excerpts or one session's questions), and an HNSW index would apply metadata filters
only after its approximate top-K, silently dropping matches. Add ``VECTOR INDEX`` once a single
namespace grows past tens of thousands of rows.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Sequence

from .embeddings import normalize_vector

_FILTER_KEY = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,63}$')
_schema_ready: set[tuple[str, int, str, int]] = set()
_schema_lock = threading.Lock()


class VectorStoreConfigurationError(RuntimeError):
    pass


def _connection_settings() -> dict[str, Any]:
    password = os.environ.get('PTSSAM_MARIADB_PASSWORD', '')
    if not password:
        raise VectorStoreConfigurationError(
            'PTSSAM_VECTOR_BACKEND=mariadb 이지만 PTSSAM_MARIADB_PASSWORD 가 없습니다. .env 를 확인하세요.')
    return {
        'host': os.environ.get('PTSSAM_MARIADB_HOST', '127.0.0.1'),
        'port': int(os.environ.get('PTSSAM_MARIADB_PORT', '53307')),
        'user': os.environ.get('PTSSAM_MARIADB_USER', 'ptssam'),
        'password': password,
        'database': os.environ.get('PTSSAM_MARIADB_DATABASE', 'ptssam'),
    }


class MariaDBVectorStore:
    def __init__(self, *, namespace: str, model_id: str, dimensions: int, kind: str = 'DOCUMENT',
                 project_id: str | None = None, session_id: str | None = None):
        if not namespace.strip() or not model_id.strip() or dimensions <= 0:
            raise ValueError('namespace, model and positive dimensions required')
        self.namespace, self.model_id, self.dimensions = namespace, model_id, dimensions
        self.kind, self.project_id, self.session_id = kind, project_id, session_id
        self._settings = _connection_settings()
        self._table = f'ai_vectors_{dimensions}'
        self._ensure_schema()

    def _connect(self):
        import pymysql
        try:
            return pymysql.connect(**self._settings, charset='utf8mb4', autocommit=True, connect_timeout=5)
        except pymysql.err.OperationalError as exc:
            raise VectorStoreConfigurationError(
                f"MariaDB 벡터 DB({self._settings['host']}:{self._settings['port']})에 연결하지 못했습니다. "
                'docker compose -f docker-compose.mariadb.yml --env-file .env up -d 로 실행하세요.') from exc

    def _ensure_schema(self) -> None:
        key = (self._settings['host'], self._settings['port'], self._settings['database'], self.dimensions)
        with _schema_lock:
            if key in _schema_ready:
                return
            with self._connect() as db, db.cursor() as cur:
                cur.execute(f'''CREATE TABLE IF NOT EXISTS {self._table} (
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    namespace VARCHAR(128) NOT NULL,
                    vector_id VARCHAR(128) NOT NULL,
                    kind VARCHAR(16) NOT NULL,
                    project_id VARCHAR(64) NULL,
                    session_id VARCHAR(64) NULL,
                    model_id VARCHAR(128) NOT NULL,
                    embedding VECTOR({self.dimensions}) NOT NULL,
                    metadata JSON NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY uq_namespace_vector (namespace, vector_id),
                    KEY ix_project (project_id),
                    KEY ix_session (session_id)
                ) DEFAULT CHARSET=utf8mb4''')
            _schema_ready.add(key)

    def _vector_text(self, vector: Sequence[float]) -> str:
        if len(vector) != self.dimensions:
            raise ValueError('vector dimension does not match namespace')
        return json.dumps(normalize_vector(vector), allow_nan=False)

    def upsert(self, *, vector_id: str, vector: Sequence[float], metadata: dict[str, Any]) -> None:
        self.upsert_many([(vector_id, vector, metadata)])

    def upsert_many(self, rows: Sequence[tuple[str, Sequence[float], dict[str, Any]]]) -> None:
        if not rows:
            return
        values = []
        for vector_id, vector, metadata in rows:
            if not vector_id.strip() or not isinstance(metadata, dict):
                raise ValueError('vector_id and metadata object are required')
            values.append((self.namespace, vector_id, self.kind, self.project_id, self.session_id, self.model_id,
                           self._vector_text(vector), json.dumps(metadata, ensure_ascii=False, allow_nan=False)))
        with self._connect() as db, db.cursor() as cur:
            cur.executemany(f'''INSERT INTO {self._table}
                (namespace, vector_id, kind, project_id, session_id, model_id, embedding, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, VEC_FromText(%s), %s)
                ON DUPLICATE KEY UPDATE embedding=VALUES(embedding), metadata=VALUES(metadata),
                    model_id=VALUES(model_id)''', values)

    def count(self) -> int:
        with self._connect() as db, db.cursor() as cur:
            cur.execute(f'SELECT COUNT(*) FROM {self._table} WHERE namespace=%s AND model_id=%s',
                        (self.namespace, self.model_id))
            return int(cur.fetchone()[0])

    def query(self, *, vector: Sequence[float], filters: dict[str, Any], limit: int) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000 or not isinstance(filters, dict):
            raise ValueError('invalid limit or filters')
        clauses, params = ['namespace=%s', 'model_id=%s'], [self.namespace, self.model_id]
        for key, value in filters.items():
            if not _FILTER_KEY.match(key):
                raise ValueError(f'invalid filter key: {key}')
            clauses.append(f"JSON_UNQUOTE(JSON_EXTRACT(metadata, '$.{key}'))=%s")
            params.append(str(value))
        target = self._vector_text(vector)
        with self._connect() as db, db.cursor() as cur:
            cur.execute(f'''SELECT vector_id, metadata, VEC_DISTANCE_COSINE(embedding, VEC_FromText(%s)) AS distance
                FROM {self._table} WHERE {' AND '.join(clauses)}
                ORDER BY distance, vector_id LIMIT %s''', [target, *params, limit])
            rows = cur.fetchall()
        return [{'vector_id': vector_id, 'score': max(-1.0, min(1.0, 1.0 - float(distance))),
                 'metadata': json.loads(metadata)} for vector_id, metadata, distance in rows]


def open_vector_store(*, namespace: str, model_id: str, dimensions: int, kind: str = 'DOCUMENT',
                      project_id: str | None = None, session_id: str | None = None):
    """Persistent store chosen by PTSSAM_VECTOR_BACKEND (pgvector | mariadb | sqlite). No silent fallback."""
    backend = os.environ.get('PTSSAM_VECTOR_BACKEND', 'sqlite').strip().lower()
    if backend in ('pgvector', 'postgres', 'postgresql'):
        from .pg_vector_store import PgVectorStore
        return PgVectorStore(namespace=namespace, model_id=model_id, dimensions=dimensions, kind=kind,
                             project_id=project_id, session_id=session_id)
    if backend == 'mariadb':
        return MariaDBVectorStore(namespace=namespace, model_id=model_id, dimensions=dimensions, kind=kind,
                                  project_id=project_id, session_id=session_id)
    if backend == 'sqlite':
        from .local_vector_store import LocalVectorStore
        path = Path(os.environ.get('PTSSAM_VECTOR_DB_PATH', '~/.local/share/ptssam/vectors.sqlite3')).expanduser()
        return LocalVectorStore(path, namespace=namespace, model_id=model_id, dimensions=dimensions)
    raise VectorStoreConfigurationError("PTSSAM_VECTOR_BACKEND must be 'pgvector', 'mariadb' or 'sqlite'.")


class CompositeVectorStore:
    """Read-only view over several namespaces (one per ingested file): exact top-K = merge of each namespace's
    top-K. Ties keep namespace order, then vector_id — the same order a single combined namespace would give
    up to exact-score ties across files."""

    def __init__(self, stores: Sequence[Any]):
        self.stores = list(stores)

    def query(self, *, vector: Sequence[float], filters: dict[str, Any], limit: int) -> list[dict[str, Any]]:
        merged = []
        for position, store in enumerate(self.stores):
            merged.extend((position, match) for match in store.query(vector=vector, filters=filters, limit=limit))
        merged.sort(key=lambda item: (-item[1]['score'], item[0], item[1]['vector_id']))
        return [match for _, match in merged[:limit]]

    def count(self) -> int:
        return sum(store.count() for store in self.stores)


def document_namespaces(doc_namespace: str | Sequence[str] | None) -> list[str]:
    """analysis_json['doc_namespace'] is a list of per-file namespaces since phase 2 (a single string before)."""
    if not doc_namespace:
        return []
    if isinstance(doc_namespace, str):
        return [doc_namespace]
    return [item for item in doc_namespace if isinstance(item, str) and item]


def open_document_store(doc_namespace: str | Sequence[str] | None, *, model_id: str, dimensions: int):
    """Evidence store for a proposal analysis: one namespace (legacy) or a composite of per-file namespaces."""
    stores = [open_vector_store(namespace=namespace, model_id=model_id, dimensions=dimensions)
              for namespace in document_namespaces(doc_namespace)]
    if not stores:
        raise ValueError('no document namespace')
    return stores[0] if len(stores) == 1 else CompositeVectorStore(stores)
