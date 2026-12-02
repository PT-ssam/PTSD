"""Ephemeral BE preparation progress. Durable job records own completion."""
import logging
import os
import time
from collections import OrderedDict
from threading import Lock, Thread

logger = logging.getLogger(__name__)
PREFIX = 'ptssam:prep:'
MAX_SCRIPT = """
local current = tonumber(redis.call('GET', KEYS[1]))
if not current or tonumber(ARGV[1]) > current then
    redis.call('SET', KEYS[1], ARGV[1], 'EX', 86400)
end
return 1
"""


def _client(url):
    from redis import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    return Redis.from_url(url, socket_timeout=0.2, socket_connect_timeout=0.2,
                          retry=Retry(NoBackoff(), 0))


class _Writer:
    """One daemon drains a bounded FIFO of latest values. It exits when idle."""
    capacity = 128
    cooldown = 2.0

    def __init__(self):
        self.lock = Lock()
        self.pending = OrderedDict()
        self.thread = None
        self.active = None

    def offer(self, url, key, percent):
        target = (url, key)
        with self.lock:
            if self.active and self.active[0] == target and percent <= self.active[1]:
                return
            previous = self.pending.get(target)
            if previous and percent <= previous[0]:
                return
            if previous is None and len(self.pending) >= self.capacity:
                self.pending.popitem(last=False)
            self.pending[target] = (percent, True)
            if self.thread is None:
                self._start_locked()

    def _start_locked(self):
        self.thread = Thread(target=self._drain, name='prep-redis', daemon=True)
        try:
            self.thread.start()
        except RuntimeError:
            # Interpreter shutdown or thread exhaustion: progress is best effort.
            self.thread = None
            self.pending.clear()

    def _drain(self):
        client = None
        client_url = None
        try:
            while True:
                with self.lock:
                    self.active = None
                    if not self.pending:
                        return
                    target, (percent, retry) = self.pending.popitem(last=False)
                    self.active = (target, percent)
                url, key = target
                try:
                    if client is None or client_url != url:
                        if client is not None:
                            client.close()
                        client = _client(url)
                        client_url = url
                    client.eval(MAX_SCRIPT, 1, PREFIX + key, percent)
                except Exception as exc:
                    logger.debug('Preparation progress unavailable (%s)', type(exc).__name__)
                    with self.lock:
                        # Prefer a newer pending value. Never evict new work for a retry.
                        if retry and target not in self.pending and len(self.pending) < self.capacity:
                            self.pending[target] = (percent, False)
                    time.sleep(self.cooldown)
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                with self.lock:
                    self.thread = None
                    if self.pending:  # A producer arrived while the client was closing.
                        self._start_locked()


_writer = _Writer()


def _after_fork():
    # A child inherits neither a live writer thread nor a usable copy of its lock.
    global _writer
    _writer = _Writer()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork)


def publish(key, percent):
    url = os.getenv('PTSSAM_PREP_REDIS_URL')
    if url:
        _writer.offer(url, key, percent)


class QuestionProgress:
    """One tracker per attempt. Each requested persona contributes equal weight."""
    def __init__(self, job_id, attempt_no, count):
        self.key = f'question:{job_id}:{attempt_no}'
        self.units = [0] * count
        self.last = -1
        self.lock = Lock()

    def update(self, index, value):
        with self.lock:
            if value <= self.units[index]:
                return
            self.units[index] = value
            average = sum(self.units) // len(self.units)
            if average <= self.last:
                return
            if average // 5 == self.last // 5 and value not in (20, 60, 80, 95):
                return
            self.last = average
        publish(self.key, average)
