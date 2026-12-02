"""File processing and callback delivery by Celery workers."""
from uuid import uuid4
import json
import logging
import mimetypes
import os
import ssl
import threading
from botocore import exceptions as s3_errors
from celery import Celery
from celery.signals import worker_ready
from pathlib import Path

import httpx

from ..ai_eval.documents import MAX_UPLOAD_BYTES
from ..ai_eval.object_storage import S3Storage, SourceNotFoundError, SourceTooLargeError
from . import store
from .keys import DOCUMENT_SUFFIX, document_key
from .scratch import job_directory, reclaim_abandoned
from .parser import ParserTimeoutError, PdfTableDetectionCrash, PdfTableHelperTimeout, parse_file, parser_timeout_seconds

log = logging.getLogger(__name__)
PARSE = 'file-parsing-jobs'
EMBED = 'file-embedding-jobs'
EXECUTION_RETRY_DELAYS = (2, 5, 15)
TRANSIENT_HTTP_STATUS = {408, 429, 500, 502, 503, 504}


class InvalidParsedArtifact(ValueError):
    """The stored document is not a supported parser result."""


def validate_parsed_artifact(data):
    try:
        document = json.loads(data)
    except (TypeError, ValueError, RecursionError) as exc:
        raise InvalidParsedArtifact('Invalid parsed doc.json') from exc
    if not isinstance(document, dict) or document.get('schema') != 'ptssam.parse/v1':
        raise InvalidParsedArtifact('Incompatible parsed doc.json')


def result_keys(kind, request):
    project, file = request['projectId'], request['fileId']
    doc_key = request.get('docJsonKey') or document_key(project, file, request.get('storageKey'))
    if kind == EMBED:
        prefix = doc_key.removesuffix(DOCUMENT_SUFFIX)
        return doc_key, f'{prefix}embeddings/{request["jobId"]}.json'
    return doc_key, doc_key


def process(kind, request, root, *, lock_fd=None):
    storage = S3Storage()
    project, file = request['projectId'], request['fileId']
    doc_key, artifact = result_keys(kind, request)
    if kind == EMBED:
        from .embedding import artifact_files, artifact_version, embed_document, legacy_artifact
        if storage.get_bytes(artifact) is None:
            doc = storage.get_bytes(doc_key)
            if doc is None:
                raise SourceNotFoundError(doc_key)
            result = embed_document(json.loads(doc), project_id=project, file_id=file)
            if artifact_version() == 'v3':
                # part 를 모두 쓴 뒤 manifest 를 마지막에 쓴다. manifest 가 보이면 part 는 이미 다 있다.
                parts, manifest = artifact_files(result, artifact)
                for key, body in parts:
                    if not storage.put_if_absent(key, body, 'application/json') and storage.get_bytes(key) != body:
                        raise ValueError('Existing embedding part differs')
                storage.put_if_absent(artifact, manifest, 'application/json')
            else:
                storage.put_if_absent(artifact, legacy_artifact(result), 'application/json')
        return artifact

    previous = storage.get_bytes(doc_key)
    if previous is not None:
        validate_parsed_artifact(previous)
        return doc_key
    source = root / ('source' + Path(request['storageKey']).suffix.lower())
    storage.download(request['storageKey'], source, max_bytes=MAX_UPLOAD_BYTES)
    doc = parse_file(source, root / 'parsed', consume_source=True, lock_fd=lock_fd)
    # 그림 분석 + 표 다시 읽기. 실패하거나 API 키가 없으면 파서 결과를 그대로 올린다.
    from .enrich import enrich_document
    try:
        enrich_document(doc)
    except Exception as exc:
        log.warning('Document enrichment failed jobId=%s: %s', request['jobId'], type(exc).__name__)
    data = doc.read_bytes()
    validate_parsed_artifact(data)
    asset_prefix = doc_key.removesuffix(DOCUMENT_SUFFIX) + 'parsed/'
    for asset in (doc.parent / 'assets').rglob('*'):
        if asset.is_file():
            if not asset.resolve().is_relative_to(doc.parent.resolve()):
                raise ValueError('Asset outside parser output')
            key = asset_prefix + asset.relative_to(doc.parent).as_posix()
            body = asset.read_bytes()
            mime = mimetypes.guess_type(asset.name)[0] or 'application/octet-stream'
            if not storage.put_if_absent(key, body, mime) and storage.get_bytes(key) != body:
                raise ValueError('Existing asset differs from parser output')
    if not storage.put_if_absent(doc_key, data, 'application/json'):
        validate_parsed_artifact(storage.get_bytes(doc_key))
    return doc_key


parser_timeout_seconds()  # 잘못된 제한 시간은 워커 기동 시 확인한다.
app = Celery('ptssam-file-jobs', broker=store.redis_url())
worker_ready.connect(reclaim_abandoned)
app.conf.update(
    task_default_queue='ptssam-file-jobs',
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    beat_schedule={'dispatch-due-files': {'task': 'ptssam.files.dispatch', 'schedule': 2.0}},
)


@app.task(name='ptssam.files.dispatch')
def dispatch_due():
    for key in store.reserve_deliveries():
        run_job.delay(key)


def publish_result(row):
    base = os.environ['PTSSAM_BE_BASE_URL'].strip().rstrip('/')
    token = os.getenv('DOCUMENT_JOB_CALLBACK_TOKEN') or os.environ['PTSSAM_BE_CALLBACK_TOKEN']
    url = base + ('' if base.endswith('/api') else '/api') + f'/internal/{row["kind"]}/{row["job_id"]}/result'
    attempts = int(row['attempts']) + 1
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            response = client.post(url, headers={'Authorization': f'Bearer {token}'},
                                   json={'status': row['status'], 'errorCode': row.get('error_code') or None})
        status = response.status_code
    except httpx.RequestError:
        status = 0
    if status == 204:
        state = 'SENT'
    elif attempts < 6 and (not status or status >= 500 or status in {408, 429}):
        state = 'PENDING'
    else:
        state = 'FAILED'
        log.warning('Callback %s %s failed: %s', row['kind'], row['job_id'], status)
    return {'callback': state, 'attempts': attempts}, 2 ** attempts if state == 'PENDING' else None


def is_transient_execution_error(error):
    if isinstance(error, s3_errors.ClientError):
        return (error.response.get('ResponseMetadata', {}).get('HTTPStatusCode') in TRANSIENT_HTTP_STATUS
                or error.response.get('Error', {}).get('Code') in {
                    'RequestTimeout', 'SlowDown', 'InternalError', 'ServiceUnavailable',
                    'Throttling', 'ThrottlingException', 'ConditionalRequestConflict',
                })
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in TRANSIENT_HTTP_STATUS
    if isinstance(error, httpx.ConnectError):
        cause = error.__cause__
        while cause is not None:
            if isinstance(cause, ssl.SSLError):
                return False
            cause = cause.__cause__
        return True
    return isinstance(error, (
        httpx.TimeoutException, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError,
        s3_errors.EndpointConnectionError, s3_errors.ConnectionClosedError,
        s3_errors.ConnectTimeoutError, s3_errors.ReadTimeoutError, s3_errors.IncompleteReadError,
    ))


def execution_result(kind, *, artifact='', error=''):
    callback = 'PENDING'
    if kind == EMBED and os.getenv('PTSSAM_EMBEDDING_CALLBACK_ENABLED', '').lower() not in {'true', '1'}:
        callback = 'SKIPPED'
    return {'status': 'FAILED' if error else 'SUCCEEDED', 'artifact_key': artifact,
            'error_code': error, 'callback': callback}, 0 if callback == 'PENDING' else None


def process_file(row):
    kind = row['kind']
    try:
        with job_directory() as (temp, lock_fd):
            artifact = process(kind, json.loads(row['request']), temp, lock_fd=lock_fd)
        return execution_result(kind, artifact=artifact)
    except PdfTableDetectionCrash as exc:
        error = 'PDF_TABLE_DETECTION_CRASH'
        log.warning('PDF table detection terminated jobId=%s physicalPages=%s signal=SIGSEGV fallbackFailed=%s',
                    row['job_id'], exc.pages, exc.fallback_failed)
    except PdfTableHelperTimeout as exc:
        error = 'DOCUMENT_PARSE_TIMEOUT'
        log.warning('PDF table helper timed out jobId=%s physicalPage=%s', row['job_id'], exc.page)
    except ParserTimeoutError:
        error = 'DOCUMENT_PARSE_TIMEOUT'
        log.warning('Parsing timed out jobId=%s', row['job_id'])
    except SourceNotFoundError:
        error = 'SOURCE_NOT_FOUND' if kind == PARSE else 'PARSED_DOCUMENT_NOT_FOUND'
    except SourceTooLargeError:
        error = 'SOURCE_TOO_LARGE'
    except Exception as exc:
        attempt = int(row['execution_attempts'])
        if attempt < store.MAX_EXECUTION_ATTEMPTS and is_transient_execution_error(exc):
            log.warning('File execution retry kind=%s jobId=%s attempt=%s errorType=%s',
                        kind, row['job_id'], attempt, type(exc).__name__)
            return {'status': 'QUEUED'}, EXECUTION_RETRY_DELAYS[attempt - 1]
        log.exception('File processing failed kind=%s jobId=%s', kind, row['job_id'])
        error = 'DOCUMENT_PARSE_FAILED' if kind == PARSE else 'EMBEDDING_FAILED'
    return execution_result(kind, error=error)


def recover_exhausted_execution(row):
    kind = row['kind']
    _, artifact = result_keys(kind, json.loads(row['request']))
    lookup_attempt = int(row.get('artifact_lookup_attempts', 0)) + 1
    can_recheck = lookup_attempt <= len(EXECUTION_RETRY_DELAYS)
    # 파싱은 이미지 저장 뒤 doc.json을 마지막에 올린다. 임베딩은 해당 jobId의 결과만 확인한다.
    try:
        storage = S3Storage()
        if kind == PARSE:
            data = storage.get_bytes(artifact)
            exists = data is not None
            if exists:
                validate_parsed_artifact(data)
        else:
            exists = storage.object_exists(artifact)
    except InvalidParsedArtifact:
        log.warning('Invalid parsed artifact jobId=%s', row['job_id'])
        return execution_result(kind, error='INVALID_PARSED_ARTIFACT')
    except Exception as exc:
        failure = 'FILE_ARTIFACT_LOOKUP_FAILED'
        if not can_recheck or not is_transient_execution_error(exc):
            log.exception('File artifact lookup failed kind=%s jobId=%s', kind, row['job_id'])
            return execution_result(kind, error=failure)
    else:
        if exists:
            return execution_result(kind, artifact=artifact)
        failure = 'FILE_EXECUTION_INTERRUPTED'

    # 이전 워커가 아직 S3 저장 중일 수 있다. 재조회만 예약하고 실행 횟수는 그대로 둔다.
    if can_recheck:
        return {'artifact_lookup_attempts': lookup_attempt}, EXECUTION_RETRY_DELAYS[lookup_attempt - 1]
    return execution_result(kind, error=failure)


@app.task(name='ptssam.files.run')
def run_job(key):
    owner = str(uuid4())
    claimed = store.claim(key, owner)
    if not claimed:
        return
    stop = threading.Event()

    def heartbeat():
        while not stop.wait(store.LEASE / 3):
            try:
                if not store.renew(key, owner):
                    return
            except Exception:
                log.exception('File job lease renewal failed')

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        row = store.client().hgetall(key)
        if claimed == store.CLAIM_EXHAUSTED:
            # 마지막 실행의 워커가 사라져도 다섯 번째 파싱이나 모델 호출은 하지 않는다.
            fields, delay = recover_exhausted_execution(row)
        elif row.get('callback') == 'PENDING':
            fields, delay = publish_result(row)
        else:
            fields, delay = process_file(row)
        store.finish(key, owner, fields, delay)
    finally:
        stop.set()
        thread.join()
