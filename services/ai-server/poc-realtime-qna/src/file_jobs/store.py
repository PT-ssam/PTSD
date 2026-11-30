"""Shared file-job state. Each job and its next delivery are committed atomically."""
import json
import os
from functools import lru_cache

from redis import Redis

PREFIX = 'ptssam:file-jobs:'
DUE = PREFIX + 'due'
LEASE = 90
MAX_EXECUTION_ATTEMPTS = 4
CLAIM_EXHAUSTED = 2


def redis_url():
    url = os.environ.get('FILE_JOBS_REDIS_URL', '').strip()
    if not url:
        raise ValueError('FILE_JOBS_REDIS_URL is required for file jobs')
    return url


@lru_cache
def client():
    return Redis.from_url(redis_url(), decode_responses=True, socket_connect_timeout=3, socket_timeout=5)


def job_key(kind, job_id):
    return PREFIX + kind + ':' + job_id


def enqueue(kind, request):
    key = job_key(kind, request['jobId'])
    payload = json.dumps(request, sort_keys=True)
    created = client().eval("""
        if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
        redis.call('HSET', KEYS[1], 'kind', ARGV[1], 'job_id', ARGV[2], 'request', ARGV[3],
                   'status', 'QUEUED', 'attempts', 0)
        redis.call('ZADD', KEYS[2], 0, KEYS[1])
        return 1
    """, 2, key, DUE, kind, request['jobId'], payload)
    row = client().hgetall(key)
    return row, not created, row['request'] != payload


def read(kind, job_id):
    return client().hgetall(job_key(kind, job_id))


def view(row):
    request = json.loads(row['request'])
    return {'jobId': row['job_id'], 'fileId': request['fileId'], 'projectId': request['projectId'],
            'status': row['status'], 'errorCode': row.get('error_code') or None,
            'artifactKey': row.get('artifact_key') or None,
            'callback': {'status': row.get('callback'), 'attempts': int(row['attempts'])}}


def reserve_deliveries(limit=32):
    # Publishing happens after reservation. A dead publisher leaves the job due again.
    return client().eval("""
        local now = tonumber(redis.call('TIME')[1])
        local jobs = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', now, 'LIMIT', 0, ARGV[1])
        for _, key in ipairs(jobs) do redis.call('ZADD', KEYS[1], now + 30, key) end
        return jobs
    """, 1, DUE, limit)


def claim(key, owner):
    # 콜백 전달은 실행 횟수에 포함하지 않는다. 소유권과 실행 횟수는 함께 갱신한다.
    return client().eval("""
        local now = tonumber(redis.call('TIME')[1])
        if redis.call('ZSCORE', KEYS[2], KEYS[1]) == false then return 0 end
        if tonumber(redis.call('HGET', KEYS[1], 'lease') or 0) > now then return 0 end
        if tonumber(redis.call('HGET', KEYS[1], 'retry_at') or 0) > now then return 0 end
        local status = redis.call('HGET', KEYS[1], 'status')
        local claimed = 1
        if status == 'QUEUED' or status == 'RUNNING' then
            local executions = tonumber(redis.call('HGET', KEYS[1], 'execution_attempts') or 0)
            if executions >= tonumber(ARGV[3]) then
                claimed = 2
            else
                redis.call('HINCRBY', KEYS[1], 'execution_attempts', 1)
                redis.call('HSET', KEYS[1], 'status', 'RUNNING')
            end
        end
        redis.call('HSET', KEYS[1], 'owner', ARGV[1], 'lease', now + ARGV[2])
        redis.call('ZADD', KEYS[2], now + ARGV[2], KEYS[1])
        return claimed
    """, 2, key, DUE, owner, LEASE, MAX_EXECUTION_ATTEMPTS)


def renew(key, owner):
    return client().eval("""
        if redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1] then return 0 end
        local deadline = tonumber(redis.call('TIME')[1]) + ARGV[2]
        redis.call('HSET', KEYS[1], 'lease', deadline)
        redis.call('ZADD', KEYS[2], deadline, KEYS[1])
        return 1
    """, 2, key, DUE, owner, LEASE)


def finish(key, owner, fields, delay=None):
    # A worker whose lease was taken over cannot overwrite its successor's result.
    args = [part for pair in fields.items() for part in pair]
    return client().eval("""
        if redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1] then return 0 end
        redis.call('HSET', KEYS[1], unpack(ARGV, 3))
        redis.call('HDEL', KEYS[1], 'owner', 'lease', 'retry_at')
        if tonumber(ARGV[2]) < 0 then redis.call('ZREM', KEYS[2], KEYS[1])
        else
            local due = tonumber(redis.call('TIME')[1]) + ARGV[2]
            redis.call('HSET', KEYS[1], 'retry_at', due)
            redis.call('ZADD', KEYS[2], due, KEYS[1])
        end
        return 1
    """, 2, key, DUE, owner, -1 if delay is None else delay, *args)
