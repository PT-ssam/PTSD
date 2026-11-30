"""AI 작업 상태 저장소 — AI 는 DB 에 직접 접근하지 않고 BE 내부 API(/internal/ai-states)로 상태를 읽고 쓴다 (PTSD-254).

상태 한 건 = (namespace, key) 문서. body 는 JSON, tag 는 목록 필터용 짧은 문자열(예: 작업 상태), version 은 쓸 때마다 1씩 오른다.

  PTSSAM_STATE_BACKEND=local (기본)  이 파드의 SQLite(PTSSAM_STATE_DB_PATH). 개발·테스트용, BE 와 같은 규칙.
  PTSSAM_STATE_BACKEND=be            BE 내부 API. 주소 PTSSAM_BE_BASE_URL, 토큰 DOCUMENT_JOB_CALLBACK_TOKEN.

쓰기 조건(expected_version)
  None  무조건 덮어쓴다(없으면 만든다).
  0     없을 때만 만든다. 이미 있으면 StateConflict.
  n     현재 버전이 n 일 때만 바꾼다. 아니면 StateConflict. 읽고 → 바꾸고 → 조건부로 쓰는 낙관적 잠금에 쓴다.

key 는 BE 규칙([A-Za-z0-9._:@-], 200자)을 따른다. 그 밖의 문자가 들어갈 수 있는 값은 safe_key() 로 감싼다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

logger = logging.getLogger(__name__)

NAMESPACE_RE = re.compile(r'[a-z][a-z0-9_]{0,39}')
KEY_RE = re.compile(r'[A-Za-z0-9._:@-]{1,200}')
TAG_RE = re.compile(r'[A-Za-z0-9._:@-]{1,64}')
PAGE_LIMIT = 500


class StateError(RuntimeError):
    pass


class StateConflict(StateError):
    """expected_version 조건이 맞지 않았다(다른 쓰기가 먼저 됐다)."""


class StateUnavailable(StateError):
    """BE 에 닿지 않거나 BE 가 처리하지 못했다."""


@dataclass(frozen=True)
class StateDoc:
    namespace: str
    key: str
    body: Any
    tag: str | None
    version: int


class StateStore(Protocol):
    def get(self, namespace: str, key: str) -> StateDoc | None: ...
    def put(self, namespace: str, key: str, body: Any, *, tag: str | None = None,
            expected_version: int | None = None) -> int: ...
    def delete(self, namespace: str, key: str) -> None: ...
    def page(self, namespace: str, *, prefix: str | None = None, tag: str | None = None,
             after: str | None = None, limit: int = 100) -> tuple[list[StateDoc], str | None]: ...


def safe_key(*parts: Any) -> str:
    """값들을 ':' 로 이은 key. BE 규칙에 맞지 않는 조각은 'h-<sha1 앞 16자>' 로 바꾼다(같은 값 → 같은 key)."""
    out = []
    for part in parts:
        text = str(part)
        if text and re.fullmatch(r'[A-Za-z0-9._@-]{1,80}', text):
            out.append(text)
        else:
            out.append('h-' + hashlib.sha1(text.encode('utf-8')).hexdigest()[:16])
    return ':'.join(out)


def _check(namespace: str, key: str | None = None, tag: str | None = None) -> None:
    if not NAMESPACE_RE.fullmatch(namespace or ''):
        raise ValueError(f'bad state namespace {namespace!r}')
    if key is not None and not KEY_RE.fullmatch(key):
        raise ValueError(f'bad state key {key!r} (use safe_key)')
    if tag is not None and not TAG_RE.fullmatch(tag):
        raise ValueError(f'bad state tag {tag!r}')


def iter_docs(store: StateStore, namespace: str, *, prefix: str | None = None, tag: str | None = None) -> Iterator[StateDoc]:
    """모든 페이지를 key 순서로 돈다."""
    after = None
    while True:
        items, after = store.page(namespace, prefix=prefix, tag=tag, after=after, limit=PAGE_LIMIT)
        yield from items
        if not after:
            return


def update(store: StateStore, namespace: str, key: str, change: Callable[[Any | None], Any | None], *,
           tag: Callable[[Any], str | None] | None = None, attempts: int = 8) -> Any | None:
    """읽기 → change(현재 body 또는 None) → 조건부 쓰기. 다른 쓰기와 겹치면 다시 읽어서 재시도한다.

    change 가 None 을 돌려주면 쓰지 않고 None 을 돌려준다(조건 불일치로 그만두는 경우)."""
    for _ in range(attempts):
        current = store.get(namespace, key)
        new_body = change(current.body if current else None)
        if new_body is None:
            return None
        try:
            store.put(namespace, key, new_body, tag=tag(new_body) if tag else (current.tag if current else None),
                      expected_version=current.version if current else 0)
            return new_body
        except StateConflict:
            time.sleep(0.01)
    raise StateConflict(f'{namespace}/{key}: too many concurrent updates')


# ------------------------------------------------------------------ local (SQLite)

class LocalStateStore:
    """BE 와 같은 규칙을 이 파드의 SQLite 로 흉내 낸다(개발·테스트)."""

    _SCHEMA = '''
    CREATE TABLE IF NOT EXISTS ai_states (
        namespace TEXT NOT NULL, state_key TEXT NOT NULL, tag TEXT, body TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (namespace, state_key)
    );
    '''

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as db:
            db.executescript(self._SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def get(self, namespace, key):
        _check(namespace, key)
        with self._connect() as db:
            row = db.execute('SELECT * FROM ai_states WHERE namespace=? AND state_key=?', (namespace, key)).fetchone()
        return self._doc(row) if row else None

    def put(self, namespace, key, body, *, tag=None, expected_version=None):
        _check(namespace, key, tag)
        if body is None:
            raise ValueError('state body is required')
        text = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
        with self._lock, self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT version FROM ai_states WHERE namespace=? AND state_key=?',
                             (namespace, key)).fetchone()
            current = row['version'] if row else None
            if expected_version is not None:
                if expected_version < 0:
                    raise ValueError('expected_version must be >= 0')
                if (expected_version == 0 and current is not None) or (expected_version > 0 and current != expected_version):
                    raise StateConflict(f'{namespace}/{key}: expected {expected_version}, found {current}')
            if current is None:
                db.execute('INSERT INTO ai_states (namespace, state_key, tag, body) VALUES (?,?,?,?)',
                           (namespace, key, tag, text))
                return 1
            db.execute('UPDATE ai_states SET tag=?, body=?, version=version+1, updated_at=CURRENT_TIMESTAMP '
                       'WHERE namespace=? AND state_key=?', (tag, text, namespace, key))
            return current + 1

    def delete(self, namespace, key):
        _check(namespace, key)
        with self._connect() as db:
            db.execute('DELETE FROM ai_states WHERE namespace=? AND state_key=?', (namespace, key))

    def page(self, namespace, *, prefix=None, tag=None, after=None, limit=100):
        _check(namespace, tag=tag)
        if not 1 <= limit <= PAGE_LIMIT:
            raise ValueError(f'limit must be 1..{PAGE_LIMIT}')
        sql, params = 'SELECT * FROM ai_states WHERE namespace=?', [namespace]
        if prefix:
            sql += ' AND substr(state_key, 1, ?) = ?'
            params += [len(prefix), prefix]
        if tag is not None:
            sql += ' AND tag=?'
            params.append(tag)
        if after:
            sql += ' AND state_key > ?'
            params.append(after)
        sql += ' ORDER BY state_key LIMIT ?'
        params.append(limit + 1)
        with self._connect() as db:
            rows = db.execute(sql, params).fetchall()
        items = [self._doc(row) for row in rows[:limit]]
        return items, (items[-1].key if len(rows) > limit else None)

    @staticmethod
    def _doc(row) -> StateDoc:
        return StateDoc(row['namespace'], row['state_key'], json.loads(row['body']), row['tag'], row['version'])


# ------------------------------------------------------------------ BE (HTTP)

def _http(method: str, url: str, headers: dict[str, str], body: Any = None, timeout: float = 10.0) -> tuple[int, Any]:
    """(status, JSON|None). status 0 = 네트워크 오류. 테스트에서 가짜로 바꾼다."""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={'Accept': 'application/json', **({'Content-Type': 'application/json'} if data else {}),
                                          **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8')
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, None


class BeStateStore:
    """BE /api/internal/ai-states. 네트워크 오류·5xx·429 는 짧게 몇 번 다시 시도하고, 그래도 안 되면 StateUnavailable."""

    RETRY_DELAYS = (0.2, 0.5, 1.0)

    def __init__(self, base_url: str, token: str, *, http: Callable[..., tuple[int, Any]] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if not base_url:
            raise StateError('PTSSAM_STATE_BACKEND=be 이지만 PTSSAM_BE_BASE_URL 이 없습니다.')
        self.base = base_url.rstrip('/') + '/api/internal/ai-states'
        self.headers = {'Authorization': f'Bearer {token}'} if token else {}
        self._http = http or _http
        self._sleep = sleep

    def _url(self, namespace: str, key: str | None = None, query: dict | None = None) -> str:
        url = f'{self.base}/{namespace}' + (f'/{urllib.parse.quote(key, safe="")}' if key is not None else '')
        if query:
            url += '?' + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        return url

    def _call(self, method: str, url: str, body: Any = None, *, retry: bool = True) -> tuple[int, Any]:
        delays = self.RETRY_DELAYS if retry else ()
        status, payload = 0, None
        for attempt in range(len(delays) + 1):
            status, payload = self._http(method, url, self.headers, body)
            if status and status < 500 and status != 429:
                return status, payload
            if attempt < len(delays):
                self._sleep(delays[attempt])
        raise StateUnavailable(f'BE ai-states {method} failed (status {status})')

    def get(self, namespace, key):
        _check(namespace, key)
        status, payload = self._call('GET', self._url(namespace, key))
        if status == 404:
            return None
        self._ok(status, 'GET')
        return self._doc(payload['data'])

    def put(self, namespace, key, body, *, tag=None, expected_version=None):
        _check(namespace, key, tag)
        if body is None:
            raise ValueError('state body is required')
        request = {'tag': tag, 'body': body, 'expectedVersion': expected_version}
        # 조건부 쓰기는 응답을 잃었을 때 다시 보내면 '내 쓰기'가 충돌로 보일 수 있다 → 재시도하지 않고 호출자가 다시 읽는다.
        status, payload = self._call('PUT', self._url(namespace, key), request, retry=expected_version is None)
        if status == 409:
            raise StateConflict(f'{namespace}/{key}: version conflict')
        self._ok(status, 'PUT')
        return int(payload['data']['version'])

    def delete(self, namespace, key):
        _check(namespace, key)
        status, _ = self._call('DELETE', self._url(namespace, key))
        self._ok(status, 'DELETE')

    def page(self, namespace, *, prefix=None, tag=None, after=None, limit=100):
        _check(namespace, tag=tag)
        status, payload = self._call('GET', self._url(namespace, query={'prefix': prefix, 'tag': tag, 'after': after,
                                                                         'limit': limit}))
        self._ok(status, 'LIST')
        data = payload['data']
        return [self._doc(item) for item in data['items']], data.get('next')

    @staticmethod
    def _ok(status: int, what: str) -> None:
        if not 200 <= status < 300:
            raise StateError(f'BE ai-states {what} rejected (status {status})')

    @staticmethod
    def _doc(item: dict) -> StateDoc:
        return StateDoc(item['namespace'], item['key'], item['body'], item.get('tag'), int(item['version']))


# ------------------------------------------------------------------ 선택

_stores: dict[tuple, StateStore] = {}
_override: StateStore | None = None
_store_lock = threading.Lock()


def backend() -> str:
    value = os.environ.get('PTSSAM_STATE_BACKEND', 'local').strip().lower() or 'local'
    if value not in ('local', 'be'):
        raise StateError(f'PTSSAM_STATE_BACKEND must be local or be, got {value!r}')
    return value


def local_path() -> Path:
    """PTSSAM_STATE_DB_PATH, 없으면 PTSSAM_LAB_DB_PATH 와 같은 폴더의 ai-state.sqlite3 (파드: /data/ai-state.sqlite3)."""
    explicit = os.environ.get('PTSSAM_STATE_DB_PATH', '').strip()
    if explicit:
        return Path(explicit).expanduser()
    lab = Path(os.environ.get('PTSSAM_LAB_DB_PATH', '~/.local/share/ptssam/ai-lab.sqlite3')).expanduser()
    return lab.parent / 'ai-state.sqlite3'


def configured_store() -> StateStore:
    """설정(백엔드·경로·주소)마다 하나씩 만들어 재사용한다. 테스트가 환경 변수를 바꾸면 다른 저장소를 쓴다."""
    with _store_lock:
        if _override is not None:
            return _override
        if backend() == 'be':
            token = (os.environ.get('DOCUMENT_JOB_CALLBACK_TOKEN', '').strip()
                     or os.environ.get('PTSSAM_BE_CALLBACK_TOKEN', '').strip())
            base = os.environ.get('PTSSAM_BE_BASE_URL', '').strip()
            key = ('be', base, token)
            if key not in _stores:
                _stores[key] = BeStateStore(base, token)
        else:
            path = local_path()
            key = ('local', str(path))
            if key not in _stores:
                _stores[key] = LocalStateStore(path)
        return _stores[key]


def reset_store(store: StateStore | None = None) -> None:
    """테스트용: store 를 주면 그 저장소만 쓰고, None 이면 설정을 다시 읽는다."""
    global _override
    with _store_lock:
        _override = store
        _stores.clear()
