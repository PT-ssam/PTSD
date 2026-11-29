from contextlib import contextmanager
import json
import os
import ssl
from uuid import uuid4

import boto3
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.stub import Stubber
import httpx
from moto import mock_aws
import pytest
from redis import Redis

from src.ai_eval.object_storage import SourceNotFoundError, SourceTooLargeError
from src.file_jobs import store


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv('FILE_JOBS_REDIS_URL', 'redis://127.0.0.1:6379/15')
    from src.file_jobs import worker
    return worker


@pytest.fixture
def job(monkeypatch, tmp_path, worker):
    url = os.getenv('FILE_JOB_TEST_REDIS_URL')
    if not url:
        pytest.skip('격리된 파일 작업 테스트 Redis 주소가 필요합니다.')
    redis = Redis.from_url(url, decode_responses=True)
    prefix = 'test:file-retry:' + uuid4().hex
    due = prefix + ':due'
    keys = []
    monkeypatch.setattr(store, 'client', lambda: redis)
    monkeypatch.setattr(store, 'PREFIX', prefix + ':')
    monkeypatch.setattr(store, 'DUE', due)
    monkeypatch.setenv('PTSSAM_EMBEDDING_CALLBACK_ENABLED', 'true')
    monkeypatch.setenv('PTSSAM_BE_BASE_URL', 'http://be.example.test')
    monkeypatch.setenv('DOCUMENT_JOB_CALLBACK_TOKEN', 'test-token')

    @contextmanager
    def job_directory():
        yield tmp_path, None

    monkeypatch.setattr(worker, 'job_directory', job_directory)

    def enqueue(kind, **fields):
        request = {'jobId': uuid4().hex, 'projectId': '1', 'fileId': '2'}
        request.update(fields)
        store.enqueue(kind, request)
        key = store.job_key(kind, request['jobId'])
        keys.append(key)
        return key, request

    yield redis, enqueue
    redis.delete(due, *keys)
    redis.close()


def make_due(redis, key):
    redis.hset(key, 'retry_at', 0)
    redis.zadd(store.DUE, {key: 0})


def http_error(status):
    request = httpx.Request('POST', 'https://embed.example.test/v1/embed')
    return httpx.HTTPStatusError('임베딩 요청 실패', request=request, response=httpx.Response(status))


def test_parsing_retries_then_publishes_success(worker, job, monkeypatch):
    """접수 재전송이 와도 파싱 요청은 그대로 유지하고, 두 번째 실행 성공만 통지한다."""
    redis, enqueue = job
    key, request = enqueue(worker.PARSE)
    executions, callbacks = [], []

    def process(kind, payload, *args, **kwargs):
        executions.append((kind, payload))
        if len(executions) == 1:
            raise ReadTimeoutError(endpoint_url='http://s3.example.test')
        return 'parsed/doc.json'

    def callback(row):
        callbacks.append(row['status'])
        return {'callback': 'SENT', 'attempts': 1}, None

    monkeypatch.setattr(worker, 'process', process)
    monkeypatch.setattr(worker, 'publish_result', callback)
    worker.run_job(key)
    queued, duplicate, conflict = store.enqueue(worker.PARSE, request)
    assert duplicate and not conflict
    assert store.view(queued)['status'] == 'QUEUED'
    assert store.view(queued)['errorCode'] is None
    worker.run_job(key)
    assert len(executions) == 1
    assert callbacks == []

    make_due(redis, key)
    worker.run_job(key)
    assert executions == [(worker.PARSE, request)] * 2
    assert redis.hget(key, 'artifact_key') == 'parsed/doc.json'
    worker.run_job(key)
    worker.run_job(key)
    assert callbacks == ['SUCCEEDED']
    assert redis.hmget(key, 'execution_attempts', 'attempts') == ['2', '1']


def test_remote_embedding_stops_after_four_executions(worker, job, monkeypatch):
    """원격 503이 이어지면 같은 요청을 네 번 실행하고 최종 실패만 한 번 통지한다."""
    from src.ai_eval.inference_client import InferenceClient
    from src.file_jobs.embedding import embedding_provider

    redis, enqueue = job
    key, request = enqueue(worker.EMBED)
    calls, callbacks = [], []
    monkeypatch.setenv('FILE_EMBEDDING_PROVIDER', 'remote')
    monkeypatch.setenv('FILE_EMBEDDING_URL', 'https://embed.example.test')
    monkeypatch.setenv('FILE_EMBEDDING_TOKEN', 't' * 32)
    monkeypatch.setenv('PTSSAM_EMBED_RETRIES', '3')

    def handler(request):
        if request.url.path == '/v1/embed':
            calls.append(request.content)
            return httpx.Response(503)
        callbacks.append(json.loads(request.content))
        return httpx.Response(204)

    client = httpx.Client(base_url='https://embed.example.test', transport=httpx.MockTransport(handler))
    callback_client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(InferenceClient, '_client', lambda self: client)
    monkeypatch.setattr(worker.httpx, 'Client', lambda **kwargs: callback_client)

    def process(kind, payload, *args, **kwargs):
        assert kind == worker.EMBED
        assert payload == request
        embedding_provider().embed(['테스트 문장'])
        pytest.fail('503 응답 후 실행이 성공하면 안 됩니다.')

    monkeypatch.setattr(worker, 'process', process)
    with client:
        for attempt in range(1, 5):
            before = int(redis.time()[0])
            worker.run_job(key)
            assert len(calls) == attempt
            assert redis.hmget(key, 'execution_attempts', 'attempts') == [str(attempt), '0']
            assert callbacks == []
            if attempt < 4:
                assert redis.hget(key, 'status') == 'QUEUED'
                delay = (2, 5, 15)[attempt - 1]
                assert before + delay <= float(redis.zscore(store.DUE, key)) <= int(redis.time()[0]) + delay
                make_due(redis, key)

        assert redis.hmget(key, 'status', 'error_code') == ['FAILED', 'EMBEDDING_FAILED']
        worker.run_job(key)
        worker.run_job(key)
    assert len(calls) == 4
    assert callbacks == [{'status': 'FAILED', 'errorCode': 'EMBEDDING_FAILED'}]
    assert redis.hmget(key, 'callback', 'execution_attempts', 'attempts') == ['SENT', '4', '1']


@pytest.mark.parametrize(('failure', 'code'), [
    (SourceNotFoundError('source.pdf'), 'SOURCE_NOT_FOUND'),
    (SourceTooLargeError('source.pdf'), 'SOURCE_TOO_LARGE'),
    (ValueError('손상된 문서'), 'DOCUMENT_PARSE_FAILED'),
    (http_error(401), 'DOCUMENT_PARSE_FAILED'),
    (http_error(403), 'DOCUMENT_PARSE_FAILED'),
    (ClientError({'Error': {'Code': 'AccessDenied'}}, 'GetObject'), 'DOCUMENT_PARSE_FAILED'),
    (TimeoutError('일반 타임아웃'), 'DOCUMENT_PARSE_FAILED'),
], ids=['원본 없음', '용량 초과', '손상 문서', '인증 실패', '권한 없음', 'S3 권한 없음', '일반 타임아웃'])
def test_permanent_failure_finishes_on_first_execution(worker, job, monkeypatch, failure, code):
    """재시도로 복구할 근거가 없는 오류는 첫 실행에서 종료한다."""
    redis, enqueue = job
    key, _ = enqueue(worker.PARSE)

    def process(*args, **kwargs):
        raise failure

    monkeypatch.setattr(worker, 'process', process)
    worker.run_job(key)
    assert redis.hmget(key, 'status', 'error_code', 'execution_attempts', 'callback') == [
        'FAILED', code, '1', 'PENDING',
    ]


def test_parser_deadline_finishes_on_first_execution(worker):
    """같은 파일이 파서 실행 한도를 넘기면 타임아웃 코드로 바로 끝낸다."""
    assert not worker.is_transient_execution_error(worker.ParserTimeoutError('파서 한도 초과'))


@pytest.mark.parametrize('failure', [
    http_error(408), http_error(429),
    ClientError({'Error': {'Code': 'SlowDown'}}, 'PutObject'),
    httpx.ConnectError('일시적 연결 오류'), httpx.ReadTimeout('일시적 읽기 오류'),
], ids=['HTTP 요청 시간 초과', 'HTTP 요청 제한', 'S3 속도 제한', '연결 오류', '읽기 시간 초과'])
def test_recognizes_transient_execution_errors(worker, failure):
    assert worker.is_transient_execution_error(failure)


def test_tls_configuration_failure_is_permanent(worker):
    """연결 예외로 감싸진 인증서 오류도 재시도에서 제외한다."""
    error = httpx.ConnectError('TLS 연결 실패')
    error.__cause__ = ssl.SSLCertVerificationError('인증서 검증 실패')
    assert not worker.is_transient_execution_error(error)


@pytest.mark.parametrize(('kind', 'scenario'), [
    pytest.param('file-parsing-jobs', 'present', id='파싱 저장 후 중단'),
    pytest.param('file-embedding-jobs', 'present', id='임베딩 저장 후 중단'),
    pytest.param('file-parsing-jobs', 'missing', id='파싱 산출물 없음'),
    pytest.param('file-embedding-jobs', 'missing', id='임베딩 산출물 없음'),
    pytest.param('file-parsing-jobs', 'late', id='파싱 첫 조회 뒤 저장'),
    pytest.param('file-embedding-jobs', 'late', id='임베딩 첫 조회 뒤 저장'),
    pytest.param('file-parsing-jobs', '503_then_success', id='파싱 GET 503 뒤 성공'),
    pytest.param('file-embedding-jobs', '503_then_success', id='임베딩 HEAD 503 뒤 성공'),
    pytest.param('file-parsing-jobs', '503_exhausted', id='파싱 GET 503 조회 소진'),
    pytest.param('file-embedding-jobs', '503_exhausted', id='임베딩 HEAD 503 조회 소진'),
    pytest.param('file-parsing-jobs', '403', id='파싱 GET 403 즉시 종료'),
    pytest.param('file-embedding-jobs', '403', id='임베딩 HEAD 403 즉시 종료'),
    pytest.param('file-parsing-jobs', 'invalid_json', id='손상된 파싱 JSON'),
    pytest.param('file-parsing-jobs', 'invalid_schema', id='지원하지 않는 파싱 스키마'),
    pytest.param('file-parsing-jobs', 'invalid_shape', id='객체가 아닌 파싱 JSON'),
])
def test_lost_fourth_execution_recovers_published_artifact(worker, job, monkeypatch, kind, scenario):
    """네 번째 소유권이 만료되면 해당 작업의 최종 산출물만 읽고 결과를 확정한다."""
    redis, enqueue = job
    source_dir = 'dev/2026.11.29/projects/1/files/2/22222222-2222-4222-8222-222222222222'
    result_dir = source_dir + '/file-jobs/v1'
    doc_key = result_dir + '/parsed/doc.json'
    if kind == worker.PARSE:
        key, _ = enqueue(kind, storageKey=source_dir + '/source.pdf')
        result_key = doc_key
        other_key = result_dir + '/parsed/assets/image.png'
        operation = 'get_object'
        schema = 'ptssam.parse/v1'
    else:
        key, request = enqueue(kind, docJsonKey=doc_key)
        result_key = f'{result_dir}/embeddings/{request["jobId"]}.json'
        other_key = f'{result_dir}/embeddings/another-job.json'
        operation = 'head_object'
        schema = 'ptssam.embedding/v2'
    bucket = 'file-job-recovery-test'
    body = {
        'invalid_json': b'{',
        'invalid_schema': b'{"schema":"other/v1"}',
        'invalid_shape': b'[]',
    }.get(scenario, json.dumps({'schema': schema}).encode())
    errors = {
        '503_then_success': [503],
        '503_exhausted': [503] * 4,
        '403': [403],
    }.get(scenario, [])

    def process(*args, **kwargs):
        pytest.fail('다섯 번째 실행이 시작됐습니다.')

    callbacks = []
    probed = []
    expected_delays = {
        'missing': (2, 5, 15),
        'late': (2,),
        '503_then_success': (2,),
        '503_exhausted': (2, 5, 15),
    }.get(scenario, ())

    def callback(row):
        callbacks.append(store.view(row))
        return {'callback': 'SENT', 'attempts': 1}, None

    monkeypatch.setattr(worker, 'process', process)
    monkeypatch.setattr(worker, 'publish_result', callback)
    with mock_aws():
        s3 = boto3.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket=bucket)
        s3.put_object(Bucket=bucket, Key=other_key, Body=b'{}')
        storage = worker.S3Storage(bucket=bucket, client=s3)
        monkeypatch.setattr(worker, 'S3Storage', lambda: storage)
        lookup = getattr(s3, operation)

        def probe(**params):
            probed.append(params['Key'])
            if errors:
                status = errors.pop(0)
                with Stubber(s3) as stub:
                    stub.add_client_error(operation, str(status), http_status_code=status, expected_params=params)
                    return lookup(**params)
            return lookup(**params)

        monkeypatch.setattr(s3, operation, probe)
        for attempt in range(1, 5):
            owner = str(attempt)
            assert store.claim(key, owner)
            assert not store.claim(key, 'duplicate')
            if attempt == 4 and scenario not in {'missing', 'late'}:
                s3.put_object(Bucket=bucket, Key=result_key, Body=body)
            redis.hset(key, 'lease', 0)
            make_due(redis, key)

        for attempt, delay in enumerate(expected_delays, start=1):
            before = int(redis.time()[0])
            worker.run_job(key)
            assert redis.hmget(key, 'status', 'execution_attempts', 'artifact_lookup_attempts', 'callback') == [
                'RUNNING', '4', str(attempt), None,
            ]
            retry_at = int(redis.hget(key, 'retry_at'))
            assert before + delay <= retry_at <= int(redis.time()[0]) + delay
            assert redis.zscore(store.DUE, key) == retry_at
            worker.run_job(key)  # 대기 중 중복 배달은 S3 조회도 하지 않는다.
            assert len(probed) == attempt
            assert not callbacks
            if scenario == 'late':
                s3.put_object(Bucket=bucket, Key=result_key, Body=body)
            make_due(redis, key)
        worker.run_job(key)
        assert not store.finish(key, '4', {'status': 'SUCCEEDED'})
        worker.run_job(key)
        worker.run_job(key)

    assert redis.hmget(key, 'execution_attempts', 'attempts', 'callback') == ['4', '1', 'SENT']
    assert probed == [result_key] * (len(expected_delays) + 1)
    assert len(callbacks) == 1
    expected_error = {
        'missing': 'FILE_EXECUTION_INTERRUPTED',
        '403': 'FILE_ARTIFACT_LOOKUP_FAILED',
        '503_exhausted': 'FILE_ARTIFACT_LOOKUP_FAILED',
        'invalid_json': 'INVALID_PARSED_ARTIFACT',
        'invalid_schema': 'INVALID_PARSED_ARTIFACT',
        'invalid_shape': 'INVALID_PARSED_ARTIFACT',
    }.get(scenario)
    recovered = expected_error is None
    assert callbacks[0]['status'] == ('SUCCEEDED' if recovered else 'FAILED')
    assert callbacks[0]['artifactKey'] == (result_key if recovered else None)
    assert callbacks[0]['errorCode'] == expected_error
    assert redis.zscore(store.DUE, key) is None
