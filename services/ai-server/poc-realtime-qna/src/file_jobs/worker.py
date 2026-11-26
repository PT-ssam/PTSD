"""File processing and callback delivery by Celery workers."""
from uuid import uuid4
import json
import logging
import mimetypes
import os
import threading
from celery import Celery
from celery.signals import worker_ready
from pathlib import Path

import httpx

from ..ai_eval.documents import MAX_UPLOAD_BYTES
from ..ai_eval.object_storage import S3Storage, SourceNotFoundError, SourceTooLargeError
from . import store
from .keys import DOCUMENT_SUFFIX, document_key
from .scratch import job_directory, reclaim_abandoned
from .parser import ParserTimeoutError, parse_file, parser_timeout_seconds

log = logging.getLogger(__name__)
PARSE = 'file-parsing-jobs'
EMBED = 'file-embedding-jobs'


def process(kind, request, root, *, lock_fd=None):
    storage = S3Storage()
    project, file = request['projectId'], request['fileId']
    doc_key = request.get('docJsonKey') or document_key(project, file, request.get('storageKey'))
    artifact_prefix = doc_key.removesuffix(DOCUMENT_SUFFIX)
    if kind == EMBED:
        from .embedding import embed_document
        artifact = f'{artifact_prefix}embeddings/{request["jobId"]}.json'
        if storage.get_bytes(artifact) is None:
            doc = storage.get_bytes(doc_key)
            if doc is None:
                raise SourceNotFoundError(doc_key)
            vectors = embed_document(json.loads(doc), project_id=project, file_id=file)
            data = json.dumps(vectors, ensure_ascii=False, allow_nan=False).encode()
            storage.put_if_absent(artifact, data, 'application/json')
        return artifact

    previous = storage.get_bytes(doc_key)
    if previous is not None:
        if json.loads(previous).get('schema') != 'ptssam.parse/v1':
            raise ValueError('Incompatible published doc.json')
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
    json.loads(data)
    for asset in (doc.parent / 'assets').rglob('*'):
        if asset.is_file():
            if not asset.resolve().is_relative_to(doc.parent.resolve()):
                raise ValueError('Asset outside parser output')
            key = artifact_prefix + 'parsed/' + asset.relative_to(doc.parent).as_posix()
            body = asset.read_bytes()
            mime = mimetypes.guess_type(asset.name)[0] or 'application/octet-stream'
            if not storage.put_if_absent(key, body, mime) and storage.get_bytes(key) != body:
                raise ValueError('Existing asset differs from parser output')
    if not storage.put_if_absent(doc_key, data, 'application/json'):
        published = json.loads(storage.get_bytes(doc_key))
        if published.get('schema') != 'ptssam.parse/v1':
            raise ValueError('Incompatible published doc.json')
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


def process_file(row):
    kind = row['kind']
    artifact = error = ''
    try:
        with job_directory() as (temp, lock_fd):
            artifact = process(kind, json.loads(row['request']), temp, lock_fd=lock_fd)
    except ParserTimeoutError:
        error = 'DOCUMENT_PARSE_TIMEOUT'
        log.warning('Parsing timed out jobId=%s', row['job_id'])
    except SourceNotFoundError:
        error = 'SOURCE_NOT_FOUND' if kind == PARSE else 'PARSED_DOCUMENT_NOT_FOUND'
    except SourceTooLargeError:
        error = 'SOURCE_TOO_LARGE'
    except Exception:
        log.exception('File processing failed kind=%s jobId=%s', kind, row['job_id'])
        error = 'DOCUMENT_PARSE_FAILED' if kind == PARSE else 'EMBEDDING_FAILED'
    callback = 'PENDING'
    if kind == EMBED and os.getenv('PTSSAM_EMBEDDING_CALLBACK_ENABLED', '').lower() not in {'true', '1'}:
        callback = 'SKIPPED'
    return {'status': 'FAILED' if error else 'SUCCEEDED', 'artifact_key': artifact,
            'error_code': error, 'callback': callback}, 0 if callback == 'PENDING' else None


@app.task(name='ptssam.files.run')
def run_job(key):
    owner = str(uuid4())
    if not store.claim(key, owner):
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
        fields, delay = publish_result(row) if row.get('callback') == 'PENDING' else process_file(row)
        store.finish(key, owner, fields, delay)
    finally:
        stop.set()
        thread.join()
