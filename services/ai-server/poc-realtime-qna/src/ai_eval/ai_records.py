"""AI 작업 기록 저장소 — BE↔AI ID 연결과 작업 기록(초안·위원·문서·평가 작업)을 ai_state 문서로 둔다 (PTSD-254).

예전에는 lab SQLite 의 ai_be_* 테이블에 SQL 로 썼다. 이제는 테이블마다 ai_state namespace 하나를 쓰고, 한 행 = 문서 한 개다.
  PTSSAM_STATE_BACKEND=local(기본)  파드의 SQLite(ai-state.sqlite3)
  PTSSAM_STATE_BACKEND=be           BE /internal/ai-states → RDS ai_states 테이블 (AI 는 DB 에 직접 접근하지 않음)

규칙
- tag 는 목록 필터용이다. 작업 기록은 status(QUEUED·RUNNING·…)를, 연결 표는 묶음 키(프로젝트 등)를 넣는다.
- 여러 요청이 같은 문서를 동시에 바꾸면 version 조건부 쓰기(ai_state.update)로 다시 읽고 다시 쓴다.
- 저장소에 닿지 못하면 RecordStoreUnavailable(호출하는 HTTP 핸들러가 503 으로 바꾼다).
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Any, Callable

from . import ai_state

TAG_RE = re.compile(r'[A-Za-z0-9._:@-]{1,64}')


class RecordStoreUnavailable(RuntimeError):
    pass


def tag_for(*parts: Any) -> str:
    """목록 묶음 키. 규칙에 맞지 않거나 64자를 넘으면 해시(같은 값 → 같은 tag)."""
    text = ':'.join(str(p) for p in parts)
    return text if TAG_RE.fullmatch(text) else 'h-' + hashlib.sha1(text.encode('utf-8')).hexdigest()[:24]


def now_seq() -> int:
    """넣은 순서(SQLite rowid 대신). 같은 프로세스 안에서 증가한다."""
    return time.time_ns()


class Table:
    """ai_state namespace 하나 = 테이블 하나. tag_of(row) 가 문서의 tag 를 정한다(기본: status)."""

    def __init__(self, namespace: str, tag_of: Callable[[dict], str | None] | None = None):
        self.namespace = namespace
        self.tag_of = tag_of or (lambda row: row.get('status'))

    # -- 내부
    @staticmethod
    def _store():
        try:
            return ai_state.configured_store()
        except ai_state.StateError as exc:
            raise RecordStoreUnavailable(str(exc)) from exc

    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ai_state.StateConflict:
            raise
        except (ai_state.StateError, OSError) as exc:
            raise RecordStoreUnavailable(f'{self.namespace}: {exc}') from exc

    def _tag(self, row: dict) -> str | None:
        value = self.tag_of(row)
        return tag_for(value) if value not in (None, '') else None

    # -- 읽기
    def get(self, key: str) -> dict | None:
        doc = self._call(self._store().get, self.namespace, key)
        return dict(doc.body) if doc else None

    def list(self, *, tag: str | None = None, prefix: str | None = None) -> list[dict]:
        store = self._store()
        docs = self._call(lambda: list(ai_state.iter_docs(store, self.namespace, prefix=prefix,
                                                          tag=tag_for(tag) if tag is not None else None)))
        return [dict(doc.body) for doc in docs]

    # -- 쓰기
    def put(self, key: str, row: dict) -> None:
        self._call(self._store().put, self.namespace, key, row, tag=self._tag(row))

    def insert(self, key: str, row: dict) -> bool:
        """없을 때만 넣는다(INSERT OR IGNORE). 넣었으면 True."""
        try:
            self._call(self._store().put, self.namespace, key, row, tag=self._tag(row), expected_version=0)
            return True
        except ai_state.StateConflict:
            return False

    def update(self, key: str, change: Callable[[dict | None], dict | None]) -> dict | None:
        """읽기 → change(현재 행 또는 None) → 조건부 쓰기(겹치면 재시도). change 가 None 이면 쓰지 않는다."""
        store = self._store()
        return self._call(ai_state.update, store, self.namespace, key, lambda body: change(dict(body) if body else None),
                          tag=self._tag, attempts=20)

    def set(self, key: str, when: Callable[[dict], bool] | None = None, **fields) -> bool:
        """행이 있고 when(행)이 참이면 fields 를 바꾼다(UPDATE … WHERE). 바꿨으면 True."""
        def change(row):
            if row is None or (when is not None and not when(row)):
                return None
            return {**row, **fields}
        return self.update(key, change) is not None

    def delete(self, key: str) -> None:
        self._call(self._store().delete, self.namespace, key)


def key(*parts: Any) -> str:
    return ai_state.safe_key(*parts)
