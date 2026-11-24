"""Background job queue: web accepts work fast, AI workers run it (docs/ai-worker-architecture.md).

Roles (PTSSAM_ROLE): ``all`` (default: one process serves the web and runs jobs) · ``web`` (enqueue only)
· ``worker`` (consume only; ``python -m src.run_worker``).

Queue (PTSSAM_JOB_QUEUE): ``inline`` (default for role all: no job rows, callers keep today's in-process
threads) · ``db`` (workers poll ``lab_jobs``) · ``redis`` (job ids pushed to a Redis list for low latency;
workers still poll the DB as a fallback). Roles web/worker default to ``db``; inline is rejected for them.

The DB row is the source of truth; the queue only carries ids. Delivery is at-least-once:
* claim is ``UPDATE … SET status='running' WHERE id=? AND status='queued'`` — a duplicate delivery loses
  the race and is dropped, so a job body runs once per attempt;
* a running job holds a lease (PTSSAM_JOB_LEASE_SEC) renewed by a heartbeat thread. A job whose lease ran
  out (worker died) is moved back to ``queued`` (``on_requeue`` hook may fence the old run) until
  ``max_attempts``; then it becomes ``failed`` and ``on_dead`` records the failure for the user.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Literal

from . import lab_store

logger = logging.getLogger('ptssam.jobs')

Role = Literal['all', 'web', 'worker']
QueueKind = Literal['inline', 'db', 'redis']
ROLES: tuple[str, ...] = ('all', 'web', 'worker')
QUEUES: tuple[str, ...] = ('inline', 'db', 'redis')
QUEUED, RUNNING, RECOVERING, DONE, FAILED = 'queued', 'running', 'recovering', 'done', 'failed'
DEFAULT_LEASE_SEC = 120.0
DEFAULT_POLL_SEC = 2.0
DEFAULT_MAX_ATTEMPTS = 3


class JobConfigurationError(RuntimeError):
    pass


def role() -> Role:
    value = os.environ.get('PTSSAM_ROLE', 'all').strip().lower() or 'all'
    if value not in ROLES:
        raise JobConfigurationError(f'PTSSAM_ROLE 은 {"/".join(ROLES)} 중 하나여야 합니다: {value!r}')
    return value  # type: ignore[return-value]


def queue_kind() -> QueueKind:
    current = role()
    value = os.environ.get('PTSSAM_JOB_QUEUE', '').strip().lower() or ('inline' if current == 'all' else 'db')
    if value not in QUEUES:
        raise JobConfigurationError(f'PTSSAM_JOB_QUEUE 는 {"/".join(QUEUES)} 중 하나여야 합니다: {value!r}')
    if value == 'inline' and current != 'all':
        raise JobConfigurationError(f'PTSSAM_ROLE={current} 에는 PTSSAM_JOB_QUEUE=db 또는 redis 가 필요합니다.')
    return value  # type: ignore[return-value]


def enabled() -> bool:
    """True when background work goes through lab_jobs; False keeps the legacy in-process threads."""
    return queue_kind() != 'inline'


def _float_env(name: str, default: float) -> float:
    try:
        return max(0.01, float(os.environ.get(name, '') or default))
    except ValueError:
        return default


def lease_sec() -> float:
    return _float_env('PTSSAM_JOB_LEASE_SEC', DEFAULT_LEASE_SEC)


def poll_sec() -> float:
    return _float_env('PTSSAM_JOB_POLL_SEC', DEFAULT_POLL_SEC)


# ---------------------------------------------------------------- handler registry

@dataclass(frozen=True)
class JobType:
    run: Callable[[dict], None]
    # Called after a stale job is taken back, before it is queued again; returns the payload to use (e.g.
    # with a new fencing token) or None to give the job up (the work is no longer wanted).
    on_requeue: Callable[[dict], dict | None] | None = None
    # Called once when a job is given up after max_attempts lost leases.
    on_dead: Callable[[dict, str], None] | None = None
    max_attempts: int = DEFAULT_MAX_ATTEMPTS


_registry: dict[str, JobType] = {}


def register(kind: str, run: Callable[[dict], None], *, on_requeue: Callable[[dict], dict | None] | None = None,
             on_dead: Callable[[dict, str], None] | None = None, max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> None:
    _registry[kind] = JobType(run, on_requeue, on_dead, max(1, max_attempts))


def job_type(kind: str) -> JobType | None:
    return _registry.get(kind)


# ---------------------------------------------------------------- job store (lab DB, next to lab_projects)

@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    payload: dict
    status: str
    attempts: int
    max_attempts: int
    worker_id: str | None
    lease_until: float | None
    error: str | None


_SCHEMA = '''CREATE TABLE IF NOT EXISTS lab_jobs (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload_json TEXT NOT NULL, dedupe_key TEXT UNIQUE,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
    worker_id TEXT, lease_until REAL, error TEXT,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, started_at REAL, finished_at REAL)'''
_COLUMNS = 'id,kind,payload_json,status,attempts,max_attempts,worker_id,lease_until,error'


def _row_job(row) -> Job:
    return Job(row['id'], row['kind'], json.loads(row['payload_json']), row['status'], row['attempts'],
               row['max_attempts'], row['worker_id'], row['lease_until'], row['error'])


class JobStore:
    """lab_jobs on the lab SQLite DB (lab_store._connect). Every transition is a conditional UPDATE."""

    def _connect(self):
        db = lab_store._connect()
        db.execute(_SCHEMA)
        db.execute('CREATE INDEX IF NOT EXISTS lab_jobs_status ON lab_jobs(status, created_at)')
        return db

    def enqueue(self, kind: str, payload: dict, *, dedupe_key: str | None = None,
                max_attempts: int | None = None) -> tuple[str, bool]:
        """Insert a queued job; returns (id, created). An existing job with the same dedupe_key is reused."""
        attempts = max_attempts or (job_type(kind).max_attempts if job_type(kind) else DEFAULT_MAX_ATTEMPTS)
        job_id, now = str(uuid.uuid4()), time.time()
        with self._connect() as db:
            created = db.execute('INSERT OR IGNORE INTO lab_jobs(id,kind,payload_json,dedupe_key,status,max_attempts,'
                                 'created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)',
                                 (job_id, kind, json.dumps(payload, ensure_ascii=False), dedupe_key, QUEUED,
                                  attempts, now, now)).rowcount > 0
            if not created:
                job_id = db.execute('SELECT id FROM lab_jobs WHERE dedupe_key=?', (dedupe_key,)).fetchone()['id']
        return job_id, created

    def get(self, job_id: str) -> Job | None:
        with self._connect() as db:
            row = db.execute(f'SELECT {_COLUMNS} FROM lab_jobs WHERE id=?', (job_id,)).fetchone()
        return _row_job(row) if row else None

    def list(self, *, status: str | None = None, kind: str | None = None) -> list[Job]:
        with self._connect() as db:
            rows = db.execute(f'SELECT {_COLUMNS} FROM lab_jobs WHERE (? IS NULL OR status=?) AND (? IS NULL OR kind=?) '
                              'ORDER BY created_at', (status, status, kind, kind)).fetchall()
        return [_row_job(row) for row in rows]

    def claim(self, job_id: str, worker_id: str, lease: float) -> Job | None:
        """Atomically take a queued job. None when another worker (or a duplicate delivery) got it first."""
        now = time.time()
        with self._connect() as db:
            won = db.execute('UPDATE lab_jobs SET status=?,worker_id=?,lease_until=?,attempts=attempts+1,'
                             'started_at=?,updated_at=? WHERE id=? AND status=?',
                             (RUNNING, worker_id, now + lease, now, now, job_id, QUEUED)).rowcount > 0
        return self.get(job_id) if won else None

    def claim_next(self, worker_id: str, lease: float, kinds: tuple[str, ...] | None = None) -> Job | None:
        """Oldest queued job of the given kinds (a lost race just tries the next candidate)."""
        with self._connect() as db:
            rows = db.execute('SELECT id,kind FROM lab_jobs WHERE status=? ORDER BY created_at LIMIT 20',
                              (QUEUED,)).fetchall()
        for row in rows:
            if kinds is not None and row['kind'] not in kinds:
                continue
            job = self.claim(row['id'], worker_id, lease)
            if job is not None:
                return job
        return None

    def heartbeat(self, job_id: str, worker_id: str, lease: float) -> bool:
        """Extend the lease; False when this worker no longer owns the job (it was recovered)."""
        now = time.time()
        with self._connect() as db:
            return db.execute('UPDATE lab_jobs SET lease_until=?,updated_at=? WHERE id=? AND worker_id=? AND status=?',
                              (now + lease, now, job_id, worker_id, RUNNING)).rowcount > 0

    def finish(self, job_id: str, worker_id: str, *, error: str | None = None) -> bool:
        now = time.time()
        with self._connect() as db:
            return db.execute('UPDATE lab_jobs SET status=?,error=?,finished_at=?,updated_at=?,lease_until=NULL '
                              'WHERE id=? AND worker_id=? AND status=?',
                              (FAILED if error else DONE, error, now, now, job_id, worker_id, RUNNING)).rowcount > 0

    def recover_stale(self, *, lease: float | None = None) -> list[tuple[str, str]]:
        """Take back jobs whose lease expired. Returns [(job_id, 'requeued'|'failed'|'cancelled')].

        Rule: running (or half-recovered) and lease_until < now → flip to 'recovering' (one recoverer wins),
        run on_requeue, then 'queued' again if attempts < max_attempts, else 'failed' + on_dead."""
        lease = lease or lease_sec()
        now = time.time()
        with self._connect() as db:
            rows = db.execute('SELECT id FROM lab_jobs WHERE status IN (?,?) AND lease_until < ?',
                              (RUNNING, RECOVERING, now)).fetchall()
        results = []
        for row in rows:
            with self._connect() as db:
                won = db.execute('UPDATE lab_jobs SET status=?,lease_until=?,updated_at=? '
                                 'WHERE id=? AND status IN (?,?) AND lease_until < ?',
                                 (RECOVERING, now + lease, now, row['id'], RUNNING, RECOVERING, now)).rowcount > 0
            if won:
                results.append((row['id'], self._settle_recovered(row['id'])))
        return results

    def _settle_recovered(self, job_id: str) -> str:
        job = self.get(job_id)
        spec = job_type(job.kind)
        payload: dict | None = job.payload
        outcome = 'requeued'
        if job.attempts >= job.max_attempts:
            outcome = 'failed'
        elif spec is not None and spec.on_requeue is not None:
            try:
                payload = spec.on_requeue(job.payload)
            except Exception:
                logger.exception('on_requeue failed for job %s; it stays recovering and is retried later', job_id)
                return 'recovering'
            outcome = 'requeued' if payload is not None else 'cancelled'
        error = {'failed': f'작업 서버가 {job.attempts}번 중단되어 포기했습니다.',
                 'cancelled': '더 이상 필요 없는 작업이라 취소했습니다.'}.get(outcome)
        now = time.time()
        with self._connect() as db:
            if outcome == 'requeued':
                db.execute('UPDATE lab_jobs SET status=?,payload_json=?,worker_id=NULL,lease_until=NULL,updated_at=? '
                           'WHERE id=? AND status=?', (QUEUED, json.dumps(payload, ensure_ascii=False), now, job_id,
                                                       RECOVERING))
            else:
                db.execute('UPDATE lab_jobs SET status=?,error=?,worker_id=NULL,lease_until=NULL,finished_at=?,'
                           'updated_at=? WHERE id=? AND status=?', (FAILED, error, now, now, job_id, RECOVERING))
        if outcome == 'failed' and spec is not None and spec.on_dead is not None:
            try:
                spec.on_dead(job.payload, error)
            except Exception:
                logger.exception('on_dead failed for job %s', job_id)
        logger.warning('job %s (%s) lease expired after attempt %d: %s', job_id, job.kind, job.attempts, outcome)
        return outcome


# ---------------------------------------------------------------- queues (carry job ids only)

class DbQueue:
    """No broker: workers find queued rows by polling lab_jobs."""

    def push(self, job_id: str) -> None:
        return None

    def pop(self, timeout: float) -> str | None:
        if timeout > 0:
            time.sleep(timeout)
        return None


class RedisQueue:
    """Redis list ``{PTSSAM_REDIS_PREFIX}:jobs`` (same connection env as question_store). Lost or duplicate
    ids are harmless: the DB claim decides, and workers fall back to polling lab_jobs."""

    def __init__(self, client=None) -> None:
        if client is None:
            import redis
            client = redis.Redis(host=os.environ.get('PTSSAM_REDIS_HOST', '127.0.0.1'),
                                 port=int(os.environ.get('PTSSAM_REDIS_PORT', '6379')),
                                 password=os.environ.get('PTSSAM_REDIS_PASSWORD') or None,
                                 db=int(os.environ.get('PTSSAM_REDIS_DB', '0')), decode_responses=True,
                                 socket_timeout=10, socket_connect_timeout=3)
        self._r = client
        self.key = f"{os.environ.get('PTSSAM_REDIS_PREFIX', 'ptssam').strip() or 'ptssam'}:jobs"

    def push(self, job_id: str) -> None:
        try:
            self._r.lpush(self.key, job_id)
        except Exception:   # the row is committed; a polling worker still finds it
            logger.warning('could not push job %s to Redis; workers will pick it up by polling', job_id,
                           exc_info=True)

    def pop(self, timeout: float) -> str | None:
        try:
            item = self._r.brpop([self.key], timeout=max(1, int(timeout)))
        except Exception:
            logger.warning('Redis job queue unavailable; polling the DB', exc_info=True)
            time.sleep(timeout)
            return None
        if not item:
            return None
        value = item[1]
        return value.decode() if isinstance(value, bytes) else value


def open_queue() -> DbQueue | RedisQueue:
    return RedisQueue() if queue_kind() == 'redis' else DbQueue()


def submit(kind: str, payload: dict, *, dedupe_key: str | None = None, store: JobStore | None = None,
           queue: DbQueue | RedisQueue | None = None) -> str:
    """Web side: record the job and notify workers. Never runs it."""
    job_id, _ = (store or JobStore()).enqueue(kind, payload, dedupe_key=dedupe_key)
    (queue or open_queue()).push(job_id)
    logger.info('queued job %s (%s)', job_id, kind)
    return job_id


# ---------------------------------------------------------------- worker

class Worker:
    """Claims jobs and runs their registered handler with a heartbeat-renewed lease."""

    def __init__(self, *, store: JobStore | None = None, queue: DbQueue | RedisQueue | None = None,
                 worker_id: str | None = None, kinds: tuple[str, ...] | None = None, lease: float | None = None,
                 poll: float | None = None) -> None:
        self.store, self.queue = store or JobStore(), queue or open_queue()
        self.worker_id = worker_id or f'{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}'
        self.kinds, self.lease, self.poll = kinds, lease or lease_sec(), poll or poll_sec()
        self.last_tick = time.time()
        self.running: set[str] = set()
        self._guard = threading.Lock()
        self._stop = threading.Event()

    def deliver(self, job_id: str) -> bool:
        """Handle one delivered id (from Redis or a poll). False when the claim was lost (duplicate)."""
        current = self.store.get(job_id)
        if current is None or (self.kinds is not None and current.kind not in self.kinds):
            return False
        job = self.store.claim(job_id, self.worker_id, self.lease)
        if job is None:
            return False
        self._execute(job)
        return True

    def run_once(self, timeout: float = 0.0) -> bool:
        """One loop step: the oldest queued row, else wait up to `timeout` for an id from the broker.
        True if a job ran. (Ids already taken via the DB are dropped by the claim.)"""
        self.last_tick = time.time()
        job = self.store.claim_next(self.worker_id, self.lease, self.kinds)
        if job is not None:
            self._execute(job)
            return True
        job_id = self.queue.pop(timeout) if timeout > 0 else None
        return job_id is not None and self.deliver(job_id)

    def _execute(self, job: Job) -> None:
        spec = job_type(job.kind)
        if spec is None or (self.kinds is not None and job.kind not in self.kinds):
            self.store.finish(job.id, self.worker_id, error=f'처리할 수 없는 작업 종류입니다: {job.kind}')
            return
        stop = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job.id, stop), daemon=True,
                                name=f'job-heartbeat-{job.id[:8]}')
        with self._guard:
            self.running.add(job.id)
        beat.start()
        error = None
        try:
            spec.run(job.payload)
        except Exception as exc:  # handlers record user-facing failures themselves; this is a last resort
            logger.exception('job %s (%s) failed', job.id, job.kind)
            error = f'{type(exc).__name__}: {exc}'[:500]
        finally:
            stop.set()
            beat.join(timeout=5)
            with self._guard:
                self.running.discard(job.id)
        if not self.store.finish(job.id, self.worker_id, error=error):
            logger.warning('job %s finished but its lease had been recovered by another worker', job.id)

    def _heartbeat(self, job_id: str, stop: threading.Event) -> None:
        while not stop.wait(self.lease / 3):
            try:
                if not self.store.heartbeat(job_id, self.worker_id, self.lease):
                    logger.warning('lost the lease of job %s', job_id)
                    return
            except Exception:
                logger.warning('job heartbeat failed for %s', job_id, exc_info=True)

    def recover(self) -> list[tuple[str, str]]:
        results = self.store.recover_stale(lease=self.lease)
        for job_id, outcome in results:
            if outcome == 'requeued':
                self.queue.push(job_id)
        return results

    def loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once(self.poll)
            except Exception:
                logger.exception('job worker loop error')
                self._stop.wait(self.poll)

    def recovery_loop(self) -> None:
        while not self._stop.wait(max(self.poll, self.lease / 2)):
            try:
                self.recover()
            except Exception:
                logger.exception('job recovery sweep failed')

    def start(self, concurrency: int = 1) -> list[threading.Thread]:
        try:
            self.recover()
        except Exception:
            logger.exception('initial job recovery sweep failed')
        threads = [threading.Thread(target=self.loop, daemon=True, name=f'job-worker-{i}') for i in range(concurrency)]
        threads.append(threading.Thread(target=self.recovery_loop, daemon=True, name='job-recovery'))
        for thread in threads:
            thread.start()
        return threads

    def stop(self) -> None:
        self._stop.set()

    def health(self) -> dict[str, Any]:
        with self._guard:
            running = sorted(self.running)
        stale = time.time() - self.last_tick > max(30.0, self.poll * 5)
        return {'ok': not stale and not self._stop.is_set(), 'role': role(), 'queue': queue_kind(),
                'worker_id': self.worker_id, 'running_jobs': running, 'last_tick_age_sec': round(time.time() - self.last_tick, 1)}


def concurrency() -> int:
    try:
        return max(1, int(os.environ.get('PTSSAM_WORKER_CONCURRENCY', '2')))
    except ValueError:
        return 2


_embedded: Worker | None = None


def start_embedded_worker() -> Worker | None:
    """Role all with a real queue: run worker threads inside the web process (single-process queue mode)."""
    global _embedded
    if role() != 'all' or not enabled() or _embedded is not None:
        return None
    _embedded = Worker()
    _embedded.start(concurrency())
    logger.info('embedded job worker %s started', _embedded.worker_id)
    return _embedded


def stop_embedded_worker() -> None:
    global _embedded
    if _embedded is not None:
        _embedded.stop()
        _embedded = None
