"""File-backed exact cosine index for local development."""
from __future__ import annotations
import json
import sqlite3
from pathlib import Path
from typing import Any, Sequence
from .embeddings import normalize_vector

class LocalVectorStore:
    def __init__(self, path: str | Path, *, namespace: str, model_id: str, dimensions: int):
        if not namespace.strip() or not model_id.strip() or dimensions <= 0 or str(path) == ':memory:':
            raise ValueError('file path, namespace, model and positive dimensions required')
        self.path = str(Path(path).expanduser())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.namespace, self.model_id, self.dimensions = namespace, model_id, dimensions
        with self._connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS vector_namespaces (namespace TEXT PRIMARY KEY, model_id TEXT NOT NULL, dimensions INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS local_vectors (namespace TEXT NOT NULL REFERENCES vector_namespaces(namespace), vector_id TEXT NOT NULL, vector_json TEXT NOT NULL, metadata_json TEXT NOT NULL, PRIMARY KEY(namespace, vector_id));''')
            db.execute('INSERT OR IGNORE INTO vector_namespaces VALUES (?, ?, ?)', (namespace, model_id, dimensions))
            stored = db.execute('SELECT model_id, dimensions FROM vector_namespaces WHERE namespace = ?', (namespace,)).fetchone()
            if tuple(stored) != (model_id, dimensions):
                raise ValueError('namespace uses a different model or dimension')

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute('PRAGMA foreign_keys = ON')
        return db

    def _vector(self, vector: Sequence[float]) -> tuple[float, ...]:
        if len(vector) != self.dimensions:
            raise ValueError('vector dimension does not match namespace')
        return normalize_vector(vector)

    def upsert(self, *, vector_id: str, vector: Sequence[float], metadata: dict[str, Any]) -> None:
        if not vector_id.strip() or not isinstance(metadata, dict):
            raise ValueError('vector_id and metadata object are required')
        encoded = json.dumps(metadata, ensure_ascii=False, allow_nan=False, sort_keys=True)
        values = json.dumps(self._vector(vector), allow_nan=False)
        with self._connect() as db:
            db.execute('''INSERT INTO local_vectors VALUES (?, ?, ?, ?) ON CONFLICT(namespace, vector_id) DO UPDATE SET vector_json=excluded.vector_json, metadata_json=excluded.metadata_json''', (self.namespace, vector_id, values, encoded))

    def query(self, *, vector: Sequence[float], filters: dict[str, Any], limit: int) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000 or not isinstance(filters, dict):
            raise ValueError('invalid limit or filters')
        target = self._vector(vector)
        with self._connect() as db:
            rows = db.execute('SELECT vector_id, vector_json, metadata_json FROM local_vectors WHERE namespace = ?', (self.namespace,)).fetchall()
        matches = []
        for vector_id, raw_vector, raw_metadata in rows:
            metadata = json.loads(raw_metadata)
            if any(key not in metadata or metadata[key] != value for key, value in filters.items()):
                continue
            score = sum(a * b for a, b in zip(target, json.loads(raw_vector), strict=True))
            matches.append({'vector_id': vector_id, 'score': max(-1.0, min(1.0, score)), 'metadata': metadata})
        return sorted(matches, key=lambda item: (-item['score'], item['vector_id']))[:limit]

    def upsert_many(self, rows) -> None:
        for vector_id, vector, metadata in rows:
            self.upsert(vector_id=vector_id, vector=vector, metadata=metadata)

    def count(self) -> int:
        with self._connect() as db:
            return int(db.execute('SELECT COUNT(*) FROM local_vectors WHERE namespace = ?', (self.namespace,)).fetchone()[0])
