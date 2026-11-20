"""Single-replica queue. Persist SQLite and its POSIX locks together on a local volume."""
import fcntl
import json
import logging
import mimetypes
import os
import tempfile
import threading
import time
from pathlib import Path

import httpx

from ..ai_eval.documents import MAX_UPLOAD_BYTES
from ..ai_eval.object_storage import S3Storage, SourceNotFoundError, SourceTooLargeError, parsed_key, file_prefix
from . import store

log = logging.getLogger(__name__)
PARSE = 'file-parsing-jobs'
EMBED = 'file-embedding-jobs'


def process(kind, request, root):
    storage = S3Storage()
    project, file = request['projectId'], request['fileId']
    doc_key = parsed_key(project, file, 'doc.json')
    if kind == EMBED:
        from .embedding import embed_document
        artifact = file_prefix(project, file) + f'embeddings/{request["jobId"]}.json'
        if storage.get_bytes(artifact) is None:
            doc = storage.get_bytes(doc_key)
            if doc is None:
                raise SourceNotFoundError(doc_key)
            vectors = embed_document(json.loads(doc), project_id=project, file_id=file)
            data = json.dumps(vectors, ensure_ascii=False, allow_nan=False).encode()
            storage.put_if_absent(artifact, data, 'application/json')
        return artifact

    from .parser import parse_file
    previous = storage.get_bytes(doc_key)
    if previous is not None:
        # Legacy project jobs published another schema at this key. Preserve
        # their artifact and surface the migration requirement to the caller.
        if json.loads(previous).get('schema') != 'ptssam.parse/v1':
            raise ValueError('Incompatible published doc.json')
        return doc_key
    source = root / ('source' + Path(request['storageKey']).suffix.lower())
    storage.download(request['storageKey'], source, max_bytes=MAX_UPLOAD_BYTES)
    doc = parse_file(source, root / 'parsed')
    data = doc.read_bytes()
    json.loads(data)
    for asset in (doc.parent / 'assets').rglob('*'):
        if asset.is_file():
            if not asset.resolve().is_relative_to(doc.parent.resolve()):
                raise ValueError('Asset outside parser output')
            key = parsed_key(project, file, asset.relative_to(doc.parent).as_posix())
            body = asset.read_bytes()
            mime = mimetypes.guess_type(asset.name)[0] or 'application/octet-stream'
            if not storage.put_if_absent(key, body, mime) and storage.get_bytes(key) != body:
                raise ValueError('Existing asset differs from parser output')
    if not storage.put_if_absent(doc_key, data, 'application/json'):
        published = json.loads(storage.get_bytes(doc_key))
        if published.get('schema') != 'ptssam.parse/v1':
            raise ValueError('Incompatible published doc.json')
    return doc_key


def process_next(kind):
    with store.connection() as db:
        row = db.execute("SELECT * FROM file_jobs WHERE kind=? AND status IN ('QUEUED','RUNNING') "
                         "ORDER BY rowid LIMIT 1", (kind,)).fetchone()
        if row is None:
            return False
        key = (kind, row['job_id'])
        db.execute("UPDATE file_jobs SET status='RUNNING' WHERE kind=? AND job_id=?", key)
    artifact = error = None
    try:
        with tempfile.TemporaryDirectory() as temp:
            artifact = process(kind, json.loads(row['request']), Path(temp))
    except SourceNotFoundError:
        error = 'SOURCE_NOT_FOUND' if kind == PARSE else 'PARSED_DOCUMENT_NOT_FOUND'
    except SourceTooLargeError:
        error = 'SOURCE_TOO_LARGE'
    except Exception:
        log.exception('%s %s failed', *key)
        error = 'DOCUMENT_PARSE_FAILED' if kind == PARSE else 'EMBEDDING_FAILED'
    callback = 'PENDING'
    if kind == EMBED and os.getenv('PTSSAM_EMBEDDING_CALLBACK_ENABLED', '').lower() not in {'true', '1'}:
        callback = 'SKIPPED'
    with store.connection() as db:
        db.execute('UPDATE file_jobs SET status=?,artifact_key=?,error_code=?,callback=? WHERE kind=? AND job_id=?',
                   ('FAILED' if error else 'SUCCEEDED', artifact, error, callback, *key))
    return True


def callback_next():
    with store.connection() as db:
        row = db.execute("SELECT * FROM file_jobs WHERE callback='PENDING' AND due<=? "
                         "ORDER BY due,rowid LIMIT 1", (time.time(),)).fetchone()
    if row is None:
        return False
    base = os.getenv('PTSSAM_BE_BASE_URL', '').strip().rstrip('/')
    token = os.getenv('DOCUMENT_JOB_CALLBACK_TOKEN') or os.getenv('PTSSAM_BE_CALLBACK_TOKEN')
    if not base or not token:
        return False  # durable pending until configuration is supplied
    path = f'/internal/{row["kind"]}/{row["job_id"]}/result'
    url = base + ('' if base.endswith('/api') else '/api') + path
    attempts = row['attempts'] + 1
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            response = client.post(url, headers={'Authorization': f'Bearer {token}'},
                                   json={'status': row['status'], 'errorCode': row['error_code']})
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
    with store.connection() as db:
        db.execute('UPDATE file_jobs SET callback=?,attempts=?,due=? WHERE kind=? AND job_id=?',
                   (state, attempts, time.time() + 2 ** attempts, row['kind'], row['job_id']))
    return True


def consume(stage, stop):
    # One active consumer per stage across processes sharing this store. Kernel
    # releases flock on process death, so the successor can resume RUNNING rows.
    while not stop.is_set():
        try:
            with Path(f'{store.path()}.{stage}.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                while not stop.is_set():
                    worked = callback_next() if stage == 'callback' else process_next(stage)
                    if not worked:
                        stop.wait(0.25)
        except BlockingIOError:
            pass
        except Exception:
            log.exception('Worker loop failed for %s', stage)
        stop.wait(1)


class Runner:
    def start(self):
        store.initialize()
        self.stop_event = threading.Event()
        self.threads = [threading.Thread(target=consume, args=(stage, self.stop_event), name=stage)
                        for stage in (PARSE, EMBED, 'callback')]
        for thread in self.threads:
            thread.start()

    def stop(self):
        self.stop_event.set()
        for thread in self.threads:
            thread.join()
