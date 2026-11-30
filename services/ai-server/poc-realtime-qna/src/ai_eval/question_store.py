"""Per-round live question set: what to ask next, without waiting for any model.

Backends (PTSSAM_QUESTION_STORE): `redis` (shared, survives app restarts within the TTL) or `memory`
(default; tests and single-process dev). There is no silent fallback: a configured Redis that is
unreachable raises QuestionStoreUnavailable.

Redis keys (prefix PTSSAM_REDIS_PREFIX, default "ptssam"), all expiring after PTSSAM_QUESTION_TTL_SEC:
  {p}:round:{rid}:q         hash  qid -> question JSON
  {p}:round:{rid}:crit      hash  qid -> criterion_key (read by the pop script)
  {p}:round:{rid}:status    hash  qid -> pending|asked|complete|incomplete|unclassified
  {p}:round:{rid}:queue     zset  qid -> score (lower = sooner; only grounded questions are queued)
  {p}:round:{rid}:failures  hash  criterion_key -> failed answers this round (2 blocks the criterion)
  {p}:round:{rid}:meta      hash  dyn_seq (boosted-score counter), jobs (pending background judgments),
                                  qver (bumped when follow-ups land), next (Luna's pre-selected question id),
                                  next_ver (qver the selection was made against), next_reason

Scores: pool questions `priority * 1_000_000 + pool index`; follow-ups `next dyn_seq` (always sooner
than any pool question, first come first served among follow-ups).
"""
from __future__ import annotations

import json
import os
import threading
from typing import Iterable

PENDING, ASKED = 'pending', 'asked'
MAX_FAILURES = 2
POOL_SCORE_BAND = 1_000_000
DEFAULT_TTL_SEC = 7 * 24 * 3600


class QuestionStoreUnavailable(RuntimeError):
    """The configured question store cannot be reached (HTTP 503)."""


def pool_score(priority: int, index: int) -> float:
    return float(min(5, max(1, int(priority or 3))) * POOL_SCORE_BAND + index)


class MemoryQuestionStore:
    def __init__(self) -> None:
        self._rounds: dict[str, dict] = {}
        self._lock = threading.Lock()

    def ping(self) -> None:
        return None

    def exists(self, rid: str) -> bool:
        with self._lock:
            return rid in self._rounds

    def load(self, rid: str, questions: Iterable[dict], *, statuses: dict | None = None,
             failures: dict | None = None) -> None:
        data = {'q': {}, 'status': {}, 'queue': {}, 'failures': dict(failures or {}), 'dyn_seq': 0, 'jobs': 0,
                'qver': 0, 'next': None}
        for item in questions:
            data['q'][item['id']] = json.loads(json.dumps(item))
            data['status'][item['id']] = (statuses or {}).get(item['id'], PENDING)
            if item.get('queue_score') is not None:
                data['queue'][item['id']] = float(item['queue_score'])
                if float(item['queue_score']) < POOL_SCORE_BAND:
                    data['dyn_seq'] = max(data['dyn_seq'], int(item['queue_score']))
        with self._lock:
            self._rounds[rid] = data

    def add_followups(self, rid: str, questions: list[dict]) -> list[dict]:
        with self._lock:
            data = self._rounds[rid]
            for item in questions:
                data['dyn_seq'] += 1
                item['queue_score'] = float(data['dyn_seq'])
                data['q'][item['id']] = json.loads(json.dumps(item))
                data['status'][item['id']] = PENDING
                data['queue'][item['id']] = item['queue_score']
            if questions:
                data['qver'] += 1      # the queue changed: a pre-selected next question is stale
                data['next'] = None
        return questions

    def _eligible(self, data: dict, qid: str) -> bool:
        if data['status'].get(qid) != PENDING:
            return False
        return data['failures'].get(data['q'][qid]['criterion_key'], 0) < MAX_FAILURES

    def pop_next(self, rid: str, exclude: Iterable[str] = ()) -> dict | None:
        skip = set(exclude)
        with self._lock:
            data = self._rounds[rid]
            for qid in sorted(data['queue'], key=lambda key: (data['queue'][key], key)):
                if data['status'].get(qid) != PENDING:
                    data['queue'].pop(qid, None)
                    continue
                if qid not in skip and self._eligible(data, qid):
                    data['status'][qid] = ASKED
                    data['queue'].pop(qid, None)
                    return json.loads(json.dumps(data['q'][qid]))
        return None

    def peek(self, rid: str, n: int = 2, exclude: Iterable[str] = ()) -> list[dict]:
        skip = set(exclude)
        with self._lock:
            data = self._rounds.get(rid)
            if data is None:
                return []
            ordered = sorted(data['queue'], key=lambda key: (data['queue'][key], key))
            return [json.loads(json.dumps(data['q'][qid])) for qid in ordered
                    if qid not in skip and self._eligible(data, qid)][:n]

    def take(self, rid: str, qid: str) -> dict | None:
        """Atomically hand out a specific question if it is still eligible (pending, criterion not blocked)."""
        with self._lock:
            data = self._rounds[rid]
            if qid not in data['queue'] or not self._eligible(data, qid):
                return None
            data['status'][qid] = ASKED
            data['queue'].pop(qid, None)
            return json.loads(json.dumps(data['q'][qid]))

    def version(self, rid: str) -> int:
        with self._lock:
            return (self._rounds.get(rid) or {}).get('qver', 0)

    def set_next(self, rid: str, qid: str, version: int, reason: str = '') -> bool:
        """Store a pre-selected next question unless the queue changed since `version` was read."""
        with self._lock:
            data = self._rounds.get(rid)
            if data is None or data['qver'] != version:
                return False
            data['next'] = {'id': qid, 'reason': reason}
            return True

    def get_next(self, rid: str) -> dict | None:
        with self._lock:
            return dict((self._rounds.get(rid) or {}).get('next') or {}) or None

    def clear_next(self, rid: str) -> None:
        with self._lock:
            if rid in self._rounds:
                self._rounds[rid]['next'] = None

    def set_status(self, rid: str, qid: str, status: str) -> None:
        with self._lock:
            self._rounds[rid]['status'][qid] = status

    def reprioritize(self, rid: str, scores: dict[str, float]) -> int:
        """Move still-queued pending questions to new scores (질문 업데이트 에이전트의 우선순위 갱신).
        Returns how many moved; a change invalidates the pre-selected next question."""
        with self._lock:
            data = self._rounds.get(rid)
            if data is None:
                return 0
            moved = 0
            for qid, score in scores.items():
                if qid in data['queue'] and data['status'].get(qid) == PENDING:
                    data['queue'][qid] = float(score)
                    data['q'][qid]['queue_score'] = float(score)
                    moved += 1
            if moved:
                data['qver'] += 1
                data['next'] = None
            return moved

    def mark_complete_if_unasked(self, rid: str, qid: str) -> bool:
        with self._lock:
            data = self._rounds[rid]
            if data['status'].get(qid) == PENDING:
                data['status'][qid] = 'complete'
                return True
            return False

    def statuses(self, rid: str) -> dict[str, str]:
        with self._lock:
            return dict(self._rounds[rid]['status'])

    def record_failure(self, rid: str, criterion_key: str, count: int) -> None:
        with self._lock:
            self._rounds[rid]['failures'][criterion_key] = count

    def failures(self, rid: str) -> dict[str, int]:
        with self._lock:
            return dict(self._rounds[rid]['failures'])

    def change_jobs(self, rid: str, delta: int) -> int:
        with self._lock:
            data = self._rounds.get(rid)
            if data is None:
                return 0
            data['jobs'] = max(0, data['jobs'] + delta)
            return data['jobs']

    def pending_jobs(self, rid: str) -> int:
        with self._lock:
            return (self._rounds.get(rid) or {}).get('jobs', 0)

    def delete(self, rid: str) -> None:
        with self._lock:
            self._rounds.pop(rid, None)


_POP_SCRIPT = """
local ids = redis.call('ZRANGE', KEYS[1], 0, -1)
local skip = {}
for i = 1, #ARGV do skip[ARGV[i]] = true end
for _, id in ipairs(ids) do
  local s = redis.call('HGET', KEYS[2], id)
  if s ~= 'pending' then
    redis.call('ZREM', KEYS[1], id)
  elseif not skip[id] then
    local c = redis.call('HGET', KEYS[3], id)
    local f = tonumber(redis.call('HGET', KEYS[4], c) or '0')
    if f < 2 then
      redis.call('HSET', KEYS[2], id, 'asked')
      redis.call('ZREM', KEYS[1], id)
      return redis.call('HGET', KEYS[5], id)
    end
  end
end
return false
"""
_COMPLETE_IF_PENDING = """
if redis.call('HGET', KEYS[1], ARGV[1]) == 'pending' then
  redis.call('HSET', KEYS[1], ARGV[1], 'complete')
  return 1
end
return 0
"""
_TAKE_SCRIPT = """
if redis.call('ZSCORE', KEYS[1], ARGV[1]) == false then return false end
if redis.call('HGET', KEYS[2], ARGV[1]) ~= 'pending' then return false end
local c = redis.call('HGET', KEYS[3], ARGV[1])
if tonumber(redis.call('HGET', KEYS[4], c) or '0') >= 2 then return false end
redis.call('HSET', KEYS[2], ARGV[1], 'asked')
redis.call('ZREM', KEYS[1], ARGV[1])
return redis.call('HGET', KEYS[5], ARGV[1])
"""
_SET_NEXT_SCRIPT = """
if tonumber(redis.call('HGET', KEYS[1], 'qver') or '0') ~= tonumber(ARGV[3]) then return 0 end
redis.call('HSET', KEYS[1], 'next', ARGV[1], 'next_reason', ARGV[2])
return 1
"""
_NAMES = ('q', 'crit', 'status', 'queue', 'failures', 'meta')


class RedisQuestionStore:
    def __init__(self) -> None:
        try:
            import redis
        except ImportError as exc:  # pragma: no cover - dependency is installed
            raise QuestionStoreUnavailable('redis 패키지가 설치되어 있지 않습니다.') from exc
        self._errors = (redis.RedisError, OSError)
        self._r = redis.Redis(host=os.environ.get('PTSSAM_REDIS_HOST', '127.0.0.1'),
                              port=int(os.environ.get('PTSSAM_REDIS_PORT', '6379')),
                              password=os.environ.get('PTSSAM_REDIS_PASSWORD') or None,
                              db=int(os.environ.get('PTSSAM_REDIS_DB', '0')), decode_responses=True,
                              socket_timeout=3, socket_connect_timeout=3)
        self._prefix = os.environ.get('PTSSAM_REDIS_PREFIX', 'ptssam').strip() or 'ptssam'
        self._ttl = int(os.environ.get('PTSSAM_QUESTION_TTL_SEC', str(DEFAULT_TTL_SEC)))
        self._pop = self._r.register_script(_POP_SCRIPT)
        self._complete = self._r.register_script(_COMPLETE_IF_PENDING)
        self._take = self._r.register_script(_TAKE_SCRIPT)
        self._set_next = self._r.register_script(_SET_NEXT_SCRIPT)

    def _k(self, rid: str, name: str) -> str:
        return f'{self._prefix}:round:{rid}:{name}'

    def _keys(self, rid: str) -> list[str]:
        return [self._k(rid, name) for name in _NAMES]

    def _call(self, fn):
        try:
            return fn()
        except self._errors as exc:
            raise QuestionStoreUnavailable(f'질문 저장소(Redis)에 연결할 수 없습니다: {type(exc).__name__}') from exc

    def _touch(self, pipe, rid: str) -> None:
        for key in self._keys(rid):
            pipe.expire(key, self._ttl)

    def ping(self) -> None:
        self._call(self._r.ping)

    def exists(self, rid: str) -> bool:
        return bool(self._call(lambda: self._r.exists(self._k(rid, 'q'))))

    def load(self, rid: str, questions: Iterable[dict], *, statuses: dict | None = None,
             failures: dict | None = None) -> None:
        questions = list(questions)

        def run():
            pipe = self._r.pipeline(transaction=True)
            pipe.delete(*self._keys(rid))
            dyn = 0
            if questions:
                pipe.hset(self._k(rid, 'q'), mapping={q['id']: json.dumps(q, ensure_ascii=False) for q in questions})
                pipe.hset(self._k(rid, 'crit'), mapping={q['id']: q['criterion_key'] for q in questions})
                pipe.hset(self._k(rid, 'status'), mapping={q['id']: (statuses or {}).get(q['id'], PENDING) for q in questions})
                queue = {q['id']: float(q['queue_score']) for q in questions if q.get('queue_score') is not None}
                if queue:
                    pipe.zadd(self._k(rid, 'queue'), queue)
                dyn = max([int(score) for score in queue.values() if score < POOL_SCORE_BAND] or [0])
            if failures:
                pipe.hset(self._k(rid, 'failures'), mapping={key: int(value) for key, value in failures.items()})
            pipe.hset(self._k(rid, 'meta'), mapping={'dyn_seq': dyn, 'jobs': 0, 'qver': 0})
            self._touch(pipe, rid)
            pipe.execute()
        self._call(run)

    def add_followups(self, rid: str, questions: list[dict]) -> list[dict]:
        def run():
            for item in questions:
                item['queue_score'] = float(self._r.hincrby(self._k(rid, 'meta'), 'dyn_seq', 1))
            pipe = self._r.pipeline(transaction=True)
            for item in questions:
                pipe.hset(self._k(rid, 'q'), item['id'], json.dumps(item, ensure_ascii=False))
                pipe.hset(self._k(rid, 'crit'), item['id'], item['criterion_key'])
                pipe.hset(self._k(rid, 'status'), item['id'], PENDING)
                pipe.zadd(self._k(rid, 'queue'), {item['id']: item['queue_score']})
            pipe.hincrby(self._k(rid, 'meta'), 'qver', 1)     # a pre-selected next question is now stale
            pipe.hdel(self._k(rid, 'meta'), 'next', 'next_reason')
            self._touch(pipe, rid)
            pipe.execute()
            return questions
        return self._call(run) if questions else questions

    def pop_next(self, rid: str, exclude: Iterable[str] = ()) -> dict | None:
        raw = self._call(lambda: self._pop(keys=[self._k(rid, 'queue'), self._k(rid, 'status'), self._k(rid, 'crit'),
                                                 self._k(rid, 'failures'), self._k(rid, 'q')], args=list(exclude)))
        return json.loads(raw) if raw else None

    def take(self, rid: str, qid: str) -> dict | None:
        raw = self._call(lambda: self._take(keys=[self._k(rid, 'queue'), self._k(rid, 'status'), self._k(rid, 'crit'),
                                                  self._k(rid, 'failures'), self._k(rid, 'q')], args=[qid]))
        return json.loads(raw) if raw else None

    def version(self, rid: str) -> int:
        return int(self._call(lambda: self._r.hget(self._k(rid, 'meta'), 'qver')) or 0)

    def set_next(self, rid: str, qid: str, version: int, reason: str = '') -> bool:
        return bool(self._call(lambda: self._set_next(keys=[self._k(rid, 'meta')], args=[qid, reason[:300], int(version)])))

    def get_next(self, rid: str) -> dict | None:
        values = self._call(lambda: self._r.hmget(self._k(rid, 'meta'), 'next', 'next_reason'))
        return {'id': values[0], 'reason': values[1] or ''} if values and values[0] else None

    def clear_next(self, rid: str) -> None:
        self._call(lambda: self._r.hdel(self._k(rid, 'meta'), 'next', 'next_reason'))

    def peek(self, rid: str, n: int = 2, exclude: Iterable[str] = ()) -> list[dict]:
        skip = set(exclude)

        def run():
            ids = [qid for qid in self._r.zrange(self._k(rid, 'queue'), 0, -1) if qid not in skip]
            if not ids:
                return []
            status = self._r.hmget(self._k(rid, 'status'), ids)
            crit = self._r.hmget(self._k(rid, 'crit'), ids)
            failures = self._r.hgetall(self._k(rid, 'failures'))
            chosen = [qid for qid, s, c in zip(ids, status, crit)
                      if s == PENDING and int(failures.get(c, 0)) < MAX_FAILURES][:n]
            return [json.loads(raw) for raw in self._r.hmget(self._k(rid, 'q'), chosen) if raw] if chosen else []
        return self._call(run)

    def set_status(self, rid: str, qid: str, status: str) -> None:
        self._call(lambda: self._r.hset(self._k(rid, 'status'), qid, status))

    def reprioritize(self, rid: str, scores: dict[str, float]) -> int:
        if not scores:
            return 0

        def run():
            ids = list(scores)
            status = self._r.hmget(self._k(rid, 'status'), ids)
            live = [qid for qid, s in zip(ids, status) if s == PENDING]
            if not live:
                return 0
            pipe = self._r.pipeline(transaction=True)
            pipe.zadd(self._k(rid, 'queue'), {qid: float(scores[qid]) for qid in live}, xx=True)
            pipe.hincrby(self._k(rid, 'meta'), 'qver', 1)
            pipe.hdel(self._k(rid, 'meta'), 'next', 'next_reason')
            self._touch(pipe, rid)
            pipe.execute()
            return len(live)
        return self._call(run)

    def mark_complete_if_unasked(self, rid: str, qid: str) -> bool:
        return bool(self._call(lambda: self._complete(keys=[self._k(rid, 'status')], args=[qid])))

    def statuses(self, rid: str) -> dict[str, str]:
        return self._call(lambda: self._r.hgetall(self._k(rid, 'status')))

    def record_failure(self, rid: str, criterion_key: str, count: int) -> None:
        self._call(lambda: self._r.hset(self._k(rid, 'failures'), criterion_key, int(count)))

    def failures(self, rid: str) -> dict[str, int]:
        return {key: int(value) for key, value in self._call(lambda: self._r.hgetall(self._k(rid, 'failures'))).items()}

    def change_jobs(self, rid: str, delta: int) -> int:
        return max(0, int(self._call(lambda: self._r.hincrby(self._k(rid, 'meta'), 'jobs', delta))))

    def pending_jobs(self, rid: str) -> int:
        return max(0, int(self._call(lambda: self._r.hget(self._k(rid, 'meta'), 'jobs')) or 0))

    def delete(self, rid: str) -> None:
        self._call(lambda: self._r.delete(*self._keys(rid)))


_memory = MemoryQuestionStore()
_redis: RedisQuestionStore | None = None
_redis_guard = threading.Lock()


def open_question_store():
    """The configured backend (PTSSAM_QUESTION_STORE=redis|memory; default memory). No fallback."""
    global _redis
    backend = os.environ.get('PTSSAM_QUESTION_STORE', 'memory').strip().lower()
    if backend == 'memory':
        return _memory
    if backend == 'redis':
        with _redis_guard:
            if _redis is None:
                _redis = RedisQuestionStore()
            return _redis
    raise QuestionStoreUnavailable("PTSSAM_QUESTION_STORE must be 'redis' or 'memory'.")


def reset_for_tests() -> None:
    global _redis
    _memory._rounds.clear()
    _redis = None
