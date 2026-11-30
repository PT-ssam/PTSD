"""BE → AI 문서 분석 작업 (/internal/document-jobs). 운영 앱(service_app)의 첫 연동 기능.

흐름:
  1. BE 가 S3 에 원본을 올리고(/complete 이후) ``POST /internal/document-jobs`` 로 jobId · projectId · files[] 를 보낸다.
  2. AI 는 요청을 검증하고 작업 상태를 SQLite 에 저장한 뒤 바로 202 를 돌려준다(접수 ≠ 완료).
  3. 프로세스 안 백그라운드 워커가 파일마다: S3 원본 내려받기 → 파싱(doc_elements) → 이미지 업로드
     → 임베딩 · 벡터 저장 → doc.json 업로드(맨 마지막) 순서로 처리한다.
  4. 끝나면 ``POST {PTSSAM_BE_BASE_URL}/api/internal/document-jobs/{jobId}/result`` 로 성공/실패를 알린다.
     콜백은 별도 스레드에서 지수 백오프로 몇 번만 재시도하고 포기한다(워커를 붙잡지 않는다). BE 는 언제든
     ``GET /internal/document-jobs/{jobId}`` 로 상태를 다시 확인할 수 있다.

멱등성: 같은 jobId 를 다시 받으면 작업을 다시 돌리지 않는다. 내용이 같으면 200 + 현재 상태(duplicate=true),
내용이 다르면 409. 실패한 작업을 다시 하려면 BE 가 새 jobId 로 요청한다.

재시작: 실행 중(RUNNING)이던 작업은 FAILED(INTERRUPTED, retryable=true)로 바꾸고 실패 콜백을 보낸다.
아직 시작 전(QUEUED)이던 작업은 한 번도 실행되지 않았으므로 다시 큐에 넣는다. 보내지 못한 콜백도 다시 보낸다.

문서 분석 성공은 프로젝트 READY 가 아니다. READY 는 BE 가 초기 페르소나 5명과 질문 풀을 저장한 뒤의 상태다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import random
import re
import sqlite3
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import dbconn, doc_elements
from .documents import MAX_UPLOAD_BYTES, SUPPORTED_EXTENSIONS, UnsupportedDocumentError
from .embeddings import configured_embedding_provider
from .object_storage import (S3Storage, SourceAccessError, SourceNotFoundError, SourceTooLargeError,
                             StorageConfigurationError, parsed_key)

logger = logging.getLogger('ptssam.document_jobs')

# ---------------------------------------------------------------------------
# 파일 종류와 개수 규칙

FileType = Literal['RFP', 'PROPOSAL', 'EXPECTED_QA', 'ADDITIONAL']
FILE_TYPE_RULES: dict[str, tuple[int, int | None, str]] = {   # (최소, 최대(None=제한 없음), 한국어 이름)
    'RFP': (1, None, 'RFP'),
    'PROPOSAL': (1, 1, '제안서'),
    'EXPECTED_QA': (0, 1, '예상 Q&A'),
    'ADDITIONAL': (0, None, '추가 자료'),
}
MAX_FILES_PER_JOB = 50
_ID_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'     # S3 경로 · 벡터 namespace 에 그대로 들어가므로 좁게 제한

JOB_STATUSES = ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED')
CALLBACK_STATUSES = ('PENDING', 'SENT', 'FAILED', 'SKIPPED')
RETRYABLE_CODES = {'INTERRUPTED', 'EMBEDDING_FAILED', 'VECTOR_STORE_FAILED', 'STORAGE_WRITE_FAILED',
                   'STORAGE_NOT_CONFIGURED', 'SOURCE_ACCESS_DENIED', 'INTERNAL_ERROR'}
INTERRUPTED_MESSAGE = 'AI 서버가 재시작되어 분석이 중단되었습니다. 새 jobId 로 다시 요청해 주세요.'


class DocumentFile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    fileId: str = Field(pattern=_ID_PATTERN)
    fileType: FileType
    storageKey: str = Field(min_length=1, max_length=1024)
    originalName: str | None = Field(default=None, max_length=255)   # 선택: 로그 · 오류 메시지용

    @field_validator('storageKey')
    @classmethod
    def _key_shape(cls, value: str) -> str:
        parts = value.split('/')
        if value.startswith('/') or any(part in ('', '.', '..') for part in parts):
            raise ValueError('storageKey 는 / 로 시작하지 않는 정상적인 S3 키여야 합니다.')
        return value


class DocumentJobRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    jobId: str = Field(pattern=_ID_PATTERN)
    projectId: str = Field(pattern=_ID_PATTERN)
    files: list[DocumentFile] = Field(min_length=1, max_length=MAX_FILES_PER_JOB)


def validate_file_set(files: list[DocumentFile]) -> list[str]:
    """개수 규칙 · fileId 중복 · 확장자 위반을 한국어 문장 목록으로 돌려준다(비어 있으면 통과)."""
    problems = []
    seen: set[str] = set()
    for item in files:
        if item.fileId in seen:
            problems.append(f'fileId {item.fileId} 가 중복되었습니다.')
        seen.add(item.fileId)
    for kind, (low, high, label) in FILE_TYPE_RULES.items():
        count = sum(1 for item in files if item.fileType == kind)
        if count < low:
            problems.append(f'{label}({kind}) 파일이 {low}개 이상 필요합니다(받은 개수 {count}).')
        if high is not None and count > high:
            problems.append(f'{label}({kind}) 파일은 최대 {high}개입니다(받은 개수 {count}).')
    for item in files:
        extension = PurePosixPath(item.storageKey).suffix.lower()
        if extension == '.hwp':
            problems.append(f'{item.fileId}: HWP 는 아직 읽을 수 없습니다. HWPX 나 PDF 로 변환해 주세요.')
        elif extension not in SUPPORTED_EXTENSIONS:
            problems.append(f'{item.fileId}: 지원하지 않는 확장자입니다({extension or "없음"}). '
                            f'지원: {", ".join(SUPPORTED_EXTENSIONS)}')
    return problems


def _error(status: int, code: str, message: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={'error': {'code': code, 'message': message, **extra}})


# ---------------------------------------------------------------------------
# 인증: /internal/* 는 공유 토큰 헤더(X-Internal-Token)로만 연다

TOKEN_HEADER = 'X-Internal-Token'


class InternalAuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def require_internal_token(request: Request) -> None:
    expected = os.environ.get('PTSSAM_INTERNAL_TOKEN', '')
    if not expected:
        # 토큰을 안 넣고 띄운 서버가 열린 채로 동작하지 않게 한다(fail closed).
        raise InternalAuthError(503, 'INTERNAL_TOKEN_NOT_CONFIGURED', 'AI 서버에 PTSSAM_INTERNAL_TOKEN 이 설정되지 않았습니다.')
    given = request.headers.get(TOKEN_HEADER, '')
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise InternalAuthError(401, 'UNAUTHORIZED', f'{TOKEN_HEADER} 헤더가 없거나 맞지 않습니다.')


async def internal_auth_error_handler(_request: Request, exc: InternalAuthError) -> JSONResponse:
    return _error(exc.status, exc.code, exc.message)


# ---------------------------------------------------------------------------
# 작업 상태 저장소 (SQLite 파일 하나; 컨테이너에서는 /data 볼륨)

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _db_path() -> Path:
    return Path(os.environ.get('PTSSAM_JOB_DB_PATH', '~/.local/share/ptssam/document-jobs.sqlite3')).expanduser()


_SCHEMA = '''
CREATE TABLE IF NOT EXISTS document_jobs (
    job_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    request_json TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    retryable INTEGER NOT NULL DEFAULT 0,
    result_json TEXT,
    callback_status TEXT,
    callback_attempts INTEGER NOT NULL DEFAULT 0,
    callback_last_error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS {chunks} (
    job_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    file_type TEXT NOT NULL,
    element_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    namespace TEXT NOT NULL,
    vector_id TEXT NOT NULL,
    text_preview TEXT NOT NULL,
    PRIMARY KEY (job_id, file_id, element_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS ix_document_jobs_status ON document_jobs(status);
'''
_db_lock = threading.RLock()
_schema_paths: set[str] = set()


def _chunks_table() -> str:
    """PostgreSQL(ai 스키마)에서는 document_job_chunks. ai.document_chunks 는 만들지 않기로 했다(근거 청크는 BE 소유)."""
    return 'document_job_chunks' if dbconn.is_postgres() else 'document_chunks'


@contextmanager
def _db():
    path = _db_path()
    with _db_lock:
        if str(path) not in _schema_paths:
            path.parent.mkdir(parents=True, exist_ok=True)
        db = dbconn.connect(path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            key = f'{dbconn.backend()}:{dbconn.schema_for(path) if dbconn.is_postgres() else path}'
            if key not in _schema_paths:
                db.executescript(_SCHEMA.replace('{chunks}', _chunks_table()))
                _schema_paths.add(key)
            yield db
            db.commit()
        finally:
            db.close()


def _insert_job(request: DocumentJobRequest, digest: str) -> tuple[bool, sqlite3.Row]:
    """(새로 넣었는지, 저장된 행). 같은 jobId 가 이미 있으면 넣지 않는다."""
    now = _now()
    payload = json.dumps(request.model_dump(), ensure_ascii=False, sort_keys=True)
    with _db() as db:
        cursor = db.execute('''INSERT INTO document_jobs (job_id, project_id, request_json, request_sha256, status,
                               created_at, updated_at) VALUES (?, ?, ?, ?, 'QUEUED', ?, ?)
                               ON CONFLICT(job_id) DO NOTHING''',
                            (request.jobId, request.projectId, payload, digest, now, now))
        row = db.execute('SELECT * FROM document_jobs WHERE job_id=?', (request.jobId,)).fetchone()
        return cursor.rowcount == 1, row


def get_job(job_id: str) -> sqlite3.Row | None:
    with _db() as db:
        return db.execute('SELECT * FROM document_jobs WHERE job_id=?', (job_id,)).fetchone()


def _update_job(job_id: str, *, expect_status: str | None = None, **fields) -> bool:
    fields['updated_at'] = _now()
    sets = ', '.join(f'{name}=?' for name in fields)
    params = list(fields.values()) + [job_id]
    where = 'job_id=?'
    if expect_status:
        where += ' AND status=?'
        params.append(expect_status)
    with _db() as db:
        return db.execute(f'UPDATE document_jobs SET {sets} WHERE {where}', params).rowcount == 1


def _replace_chunks(job_id: str, file_id: str, rows: list[tuple]) -> None:
    with _db() as db:
        db.execute(f'DELETE FROM {_chunks_table()} WHERE job_id=? AND file_id=?', (job_id, file_id))
        db.executemany(f'''INSERT INTO {_chunks_table()} (job_id, project_id, file_id, file_type, element_id, chunk_index,
                          char_start, char_end, namespace, vector_id, text_preview)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', rows)


def list_chunks(job_id: str) -> list[dict]:
    with _db() as db:
        rows = db.execute(f'''SELECT * FROM {_chunks_table()} WHERE job_id=?
                             ORDER BY rowid''', (job_id,)).fetchall()
    return [{'chunkId': f'{row["file_id"]}:{row["element_id"]}#{row["chunk_index"]}', 'fileId': row['file_id'],
             'fileType': row['file_type'], 'elementId': row['element_id'], 'chunkIndex': row['chunk_index'],
             'charStart': row['char_start'], 'charEnd': row['char_end'], 'namespace': row['namespace'],
             'vectorId': row['vector_id'], 'textPreview': row['text_preview']} for row in rows]


def job_view(row: sqlite3.Row, *, include_callback: bool = True) -> dict[str, Any]:
    """GET 응답 겸 콜백 본문. 파일 본문은 넣지 않고 S3 키와 개수만 넣는다."""
    request = json.loads(row['request_json'])
    result = json.loads(row['result_json']) if row['result_json'] else {}
    by_id = {item['fileId']: item for item in result.get('files', [])}
    files = []
    for item in request['files']:
        files.append(by_id.get(item['fileId']) or {'fileId': item['fileId'], 'fileType': item['fileType'],
                                                   'status': 'PENDING'})
    view = {
        'jobId': row['job_id'],
        'projectId': row['project_id'],
        'status': row['status'],
        'error': ({'code': row['error_code'], 'message': row['error_message'], 'retryable': bool(row['retryable'])}
                  if row['error_code'] else None),
        'files': files,
        'embedding': result.get('embedding'),
        'createdAt': row['created_at'],
        'startedAt': row['started_at'],
        'finishedAt': row['finished_at'],
    }
    if include_callback:
        view['callback'] = {'status': row['callback_status'], 'attempts': row['callback_attempts'],
                            'lastError': row['callback_last_error']}
    return view


# ---------------------------------------------------------------------------
# 작업 실행

# 테스트에서 바꿔 끼우는 지점(실제 운영에서는 기본값 그대로 쓴다)
embedding_provider_factory = configured_embedding_provider
storage_factory = S3Storage
callback_transport: httpx.BaseTransport | None = None


class JobFailure(Exception):
    def __init__(self, code: str, message: str, file_id: str | None = None):
        super().__init__(message)
        self.code, self.message, self.file_id = code, message, file_id


def vector_namespace(project_id: str, file_id: str) -> str:
    # proposals 의 문서 근거 namespace(doc:<projectId>:...)와 접두어가 같아 프로젝트 삭제 정리에 함께 걸린다.
    return f'doc:{project_id}:file:{file_id}'


def _delete_namespace(namespace: str) -> None:
    from .proposals import _delete_vectors      # 두 백엔드(sqlite · mariadb) 삭제를 이미 다루는 기존 함수 재사용
    _delete_vectors(namespaces=[namespace])


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _korean_parse_error(exc: Exception) -> str:
    message = str(exc)
    if isinstance(exc, UnicodeError):
        return '텍스트 파일은 UTF-8 인코딩이어야 합니다.'
    if re.search(r'[가-힣]', message):
        return message
    if 'no extractable text' in message:
        return '읽을 수 있는 글자가 없습니다(스캔 이미지 문서는 OCR 이 필요합니다).'
    if 'encrypted' in message:
        return '암호가 걸린 PDF 는 읽을 수 없습니다.'
    return '파일이 손상되었거나 형식이 올바르지 않습니다.'


def _process_file(job_id: str, project_id: str, item: dict, storage: S3Storage, provider, workdir: Path) -> dict:
    file_id, file_type, key = item['fileId'], item['fileType'], item['storageKey']
    label = item.get('originalName') or file_id
    source = workdir / f'{file_id}{PurePosixPath(key).suffix.lower()}'
    try:
        size = storage.download(key, source, max_bytes=MAX_UPLOAD_BYTES)
    except SourceNotFoundError as exc:
        raise JobFailure('SOURCE_NOT_FOUND', f'{label}: S3 원본({key})을 찾을 수 없습니다.', file_id) from exc
    except SourceAccessError as exc:
        raise JobFailure('SOURCE_ACCESS_DENIED', f'{label}: S3 원본({key})을 읽을 권한이 없습니다.', file_id) from exc
    except SourceTooLargeError as exc:
        raise JobFailure('SOURCE_TOO_LARGE', f'{label}: 파일이 {MAX_UPLOAD_BYTES // (1024 * 1024)}MiB 를 넘습니다.',
                         file_id) from exc

    try:
        parsed = doc_elements.parse_file(source)
    except UnsupportedDocumentError as exc:
        raise JobFailure('UNSUPPORTED_FILE_TYPE', f'{label}: {exc}', file_id) from exc
    except (ValueError, UnicodeError) as exc:
        raise JobFailure('PARSE_FAILED', f'{label}: 파일을 읽지 못했습니다. {_korean_parse_error(exc)}', file_id) from exc
    doc = doc_elements.build_doc_json(parsed, project_id=project_id, file_id=file_id, file_type=file_type,
                                      storage_key=key, sha256=_sha256_file(source), size_bytes=size)

    # 1) 이미지 먼저 올린다. doc.json 이 보이면 거기서 가리키는 자산은 항상 이미 있어야 한다.
    try:
        for asset in parsed.assets:
            storage.put_bytes(parsed_key(project_id, file_id, asset.path), asset.data, asset.content_type)
    except Exception as exc:
        raise JobFailure('STORAGE_WRITE_FAILED', f'{label}: 추출 이미지를 S3 에 올리지 못했습니다.', file_id) from exc

    # 2) 임베딩 · 벡터 저장 (BE 가 따로 /v1/embed 를 부르지 않는다)
    chunks = doc_elements.chunk_elements(parsed.elements)
    namespace = vector_namespace(project_id, file_id)
    try:
        vectors = []
        for start in range(0, len(chunks), 64):
            vectors.extend(provider.embed([chunk.text for chunk in chunks[start:start + 64]]))
    except Exception as exc:
        raise JobFailure('EMBEDDING_FAILED', f'{label}: 임베딩을 만들지 못했습니다.', file_id) from exc
    try:
        from .mariadb_vector_store import open_vector_store
        _delete_namespace(namespace)       # 같은 fileId 를 다시 분석하면 이전 청크를 지우고 새로 넣는다
        store = open_vector_store(namespace=namespace, model_id=provider.model_id, dimensions=provider.dimensions,
                                  kind='DOCUMENT', project_id=project_id)
        parts_per_element: dict[str, int] = {}
        for chunk in chunks:
            parts_per_element[chunk.element_id] = parts_per_element.get(chunk.element_id, 0) + 1
        rows = []
        for chunk, vector in zip(chunks, vectors, strict=True):
            # 기존 근거 locator 규칙과 같게: 요소가 여러 청크로 나뉘면 :part:K(1부터)를 붙인다.
            locator = chunk.element_id if parts_per_element[chunk.element_id] == 1 \
                else f'{chunk.element_id}:part:{chunk.chunk_index + 1}'
            rows.append((f'{chunk.element_id}#{chunk.chunk_index}', vector.vector, {
                # EvidenceExcerpt 와 같은 4개 필드 + 화면에서 원문 위치를 다시 여는 데 필요한 식별자
                'file_id': file_id, 'source_type': file_type, 'locator': locator, 'quote': chunk.text,
                'project_id': project_id, 'element_id': chunk.element_id, 'chunk_index': chunk.chunk_index,
                'char_start': chunk.char_start, 'char_end': chunk.char_end, 'job_id': job_id,
            }))
        store.upsert_many(rows)
    except Exception as exc:
        raise JobFailure('VECTOR_STORE_FAILED', f'{label}: 벡터 저장소에 저장하지 못했습니다.', file_id) from exc
    _replace_chunks(job_id, file_id, [
        (job_id, project_id, file_id, file_type, chunk.element_id, chunk.chunk_index, chunk.char_start, chunk.char_end,
         namespace, f'{chunk.element_id}#{chunk.chunk_index}', chunk.text[:200]) for chunk in chunks])

    # 3) doc.json 은 맨 마지막. BE 는 doc.json 이 있으면 그 파일의 이미지 · 벡터가 모두 준비됐다고 봐도 된다.
    doc_key = parsed_key(project_id, file_id, 'doc.json')
    try:
        storage.put_bytes(doc_key, json.dumps(doc, ensure_ascii=False).encode('utf-8'),
                          'application/json; charset=utf-8')
    except Exception as exc:
        raise JobFailure('STORAGE_WRITE_FAILED', f'{label}: doc.json 을 S3 에 올리지 못했습니다.', file_id) from exc
    return {'fileId': file_id, 'fileType': file_type, 'status': 'SUCCEEDED', 'docJsonKey': doc_key,
            'assetPrefix': parsed_key(project_id, file_id, 'assets/'), 'assetCount': len(parsed.assets),
            'elementCount': len(parsed.elements), 'chunkCount': len(chunks), 'pageCount': parsed.page_count,
            'warnings': parsed.warnings, 'error': None}


def run_job(job_id: str) -> None:
    """워커 스레드 진입점. 어떤 경우에도 작업을 RUNNING 으로 남기지 않는다."""
    if not _update_job(job_id, expect_status='QUEUED', status='RUNNING', started_at=_now()):
        return      # 이미 다른 경로에서 시작했거나 끝난 작업
    row = get_job(job_id)
    request = json.loads(row['request_json'])
    project_id = request['projectId']
    results: list[dict] = []
    embedding_meta: dict | None = None
    try:
        try:
            storage = storage_factory()
        except StorageConfigurationError as exc:
            raise JobFailure('STORAGE_NOT_CONFIGURED', str(exc)) from exc
        try:
            provider = embedding_provider_factory()
        except Exception as exc:
            raise JobFailure('EMBEDDING_FAILED', '임베딩 모델을 준비하지 못했습니다.') from exc
        embedding_meta = {'model': provider.model_id, 'dimensions': provider.dimensions, 'chunkCount': 0,
                          'vectorBackend': os.environ.get('PTSSAM_VECTOR_BACKEND', 'sqlite').strip().lower()}
        with tempfile.TemporaryDirectory(prefix='ptssam-docjob-') as temp:
            for item in request['files']:
                started = time.perf_counter()
                result = _process_file(job_id, project_id, item, storage, provider, Path(temp))
                result['elapsedSec'] = round(time.perf_counter() - started, 2)
                results.append(result)
                embedding_meta['chunkCount'] += result['chunkCount']
                logger.info('document job %s: file %s done (%d elements, %d chunks, %d assets)', job_id,
                            item['fileId'], result['elementCount'], result['chunkCount'], result['assetCount'])
        _finish(job_id, 'SUCCEEDED', results, embedding_meta)
    except Exception as exc:
        if isinstance(exc, JobFailure):
            failure = exc
            logger.warning('document job %s failed: %s %s', job_id, exc.code, exc.message, exc_info=exc.__cause__)
        else:
            logger.exception('document job %s failed unexpectedly', job_id)
            failure = JobFailure('INTERNAL_ERROR', '분석 중 예상하지 못한 오류가 발생했습니다.')
        done = {item['fileId'] for item in results}
        for item in request['files']:
            if item['fileId'] in done:
                continue
            failed = item['fileId'] == failure.file_id
            results.append({'fileId': item['fileId'], 'fileType': item['fileType'],
                            'status': 'FAILED' if failed else 'SKIPPED',
                            'error': {'code': failure.code, 'message': failure.message} if failed else None})
        _finish(job_id, 'FAILED', results, embedding_meta, failure)


def _finish(job_id: str, status: str, results: list[dict], embedding: dict | None,
            failure: JobFailure | None = None) -> None:
    order = {item['fileId']: index for index, item in
             enumerate(json.loads(get_job(job_id)['request_json'])['files'])}
    results.sort(key=lambda item: order.get(item['fileId'], 0))
    _update_job(job_id, status=status, finished_at=_now(),
                result_json=json.dumps({'files': results, 'embedding': embedding}, ensure_ascii=False),
                error_code=failure.code if failure else None, error_message=failure.message if failure else None,
                retryable=int(bool(failure and failure.code in RETRYABLE_CODES)),
                callback_status='PENDING')
    runner.submit_callback(job_id)


# ---------------------------------------------------------------------------
# BE 콜백 (재시도 · 백오프, 워커와 다른 스레드)

def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, '') or default))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, '') or default))
    except ValueError:
        return default


def send_callback(job_id: str, stop: threading.Event) -> None:
    row = get_job(job_id)
    if row is None or row['callback_status'] != 'PENDING':
        return
    base = os.environ.get('PTSSAM_BE_BASE_URL', '').strip().rstrip('/')
    if not base:
        logger.warning('PTSSAM_BE_BASE_URL is not set; skip callback for document job %s', job_id)
        _update_job(job_id, callback_status='SKIPPED', callback_last_error='PTSSAM_BE_BASE_URL 미설정')
        return
    token = os.environ.get('PTSSAM_BE_CALLBACK_TOKEN', '') or os.environ.get('PTSSAM_INTERNAL_TOKEN', '')
    url = f'{base}/api/internal/document-jobs/{job_id}/result'
    body = job_view(row, include_callback=False)
    attempts_max = _env_int('PTSSAM_CALLBACK_MAX_ATTEMPTS', 6)
    backoff = _env_float('PTSSAM_CALLBACK_BACKOFF_SEC', 2.0)
    timeout = _env_float('PTSSAM_CALLBACK_TIMEOUT_SEC', 10.0)
    attempts = row['callback_attempts']
    while attempts < attempts_max and not stop.is_set():
        attempts += 1
        error = None
        retry = True
        try:
            with httpx.Client(timeout=timeout, transport=callback_transport, trust_env=False) as client:
                response = client.post(url, json=body, headers={TOKEN_HEADER: token})
            if 200 <= response.status_code < 300:
                _update_job(job_id, callback_status='SENT', callback_attempts=attempts, callback_last_error=None)
                logger.info('document job %s callback sent (attempt %d)', job_id, attempts)
                return
            error = f'HTTP {response.status_code}'
            # 4xx 는 요청 자체가 거절된 것이라 다시 보내도 같다. 408 · 409(일시 경합) · 429 만 재시도한다.
            retry = response.status_code >= 500 or response.status_code in {408, 409, 429}
        except httpx.HTTPError as exc:
            error = f'{type(exc).__name__}: {exc}'[:500]
        _update_job(job_id, callback_attempts=attempts, callback_last_error=error)
        logger.warning('document job %s callback attempt %d failed: %s', job_id, attempts, error)
        if not retry:
            break
        if attempts < attempts_max:
            delay = min(60.0, backoff * (2 ** (attempts - 1)))
            stop.wait(delay * (0.8 + 0.4 * random.random()))
    if stop.is_set() and attempts < attempts_max:
        return      # 종료 중: PENDING 으로 남겨 두고 다음 기동 때 다시 보낸다
    _update_job(job_id, callback_status='FAILED')
    logger.error('document job %s callback gave up after %d attempts', job_id, attempts)


# ---------------------------------------------------------------------------
# 프로세스 안 워커

class JobRunner:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: ThreadPoolExecutor | None = None
        self._callbacks: ThreadPoolExecutor | None = None
        self._stop = threading.Event()
        self._stopped = False
        self._futures: set[Future] = set()

    def start(self) -> None:
        with self._lock:
            if self._jobs is not None:
                return
            self._stop = threading.Event()
            self._stopped = False
            self._jobs = ThreadPoolExecutor(_env_int('PTSSAM_DOCUMENT_JOB_WORKERS', 1), thread_name_prefix='doc-job')
            self._callbacks = ThreadPoolExecutor(2, thread_name_prefix='doc-job-callback')
        self.recover()

    def stop(self) -> None:
        with self._lock:
            jobs, callbacks = self._jobs, self._callbacks
            self._jobs = self._callbacks = None
            self._stopped = True
            self._stop.set()
        for executor in (jobs, callbacks):
            if executor is not None:
                executor.shutdown(wait=True, cancel_futures=True)

    def _track(self, future: Future) -> None:
        with self._lock:
            self._futures.add(future)
        future.add_done_callback(lambda done: self._futures.discard(done))

    def submit_job(self, job_id: str) -> None:
        self.start()
        self._track(self._jobs.submit(run_job, job_id))

    def submit_callback(self, job_id: str) -> None:
        with self._lock:
            callbacks, stopped = self._callbacks, self._stopped
        if callbacks is None and stopped:
            return      # 종료 중에 끝난 작업: 콜백은 PENDING 으로 남고 다음 기동 때 recover() 가 보낸다
        if callbacks is None:
            self.start()
            callbacks = self._callbacks
        try:
            self._track(callbacks.submit(send_callback, job_id, self._stop))
        except RuntimeError:        # 막 종료된 executor
            pass

    def recover(self) -> dict[str, int]:
        """재시작 직후: RUNNING → FAILED(INTERRUPTED) + 실패 콜백, QUEUED → 다시 큐, 못 보낸 콜백 → 재전송."""
        with _db() as db:
            interrupted = [row['job_id'] for row in db.execute("SELECT job_id FROM document_jobs WHERE status='RUNNING'")]
            queued = [row['job_id'] for row in db.execute(
                "SELECT job_id FROM document_jobs WHERE status='QUEUED' ORDER BY created_at")]
            pending = [row['job_id'] for row in db.execute(
                "SELECT job_id FROM document_jobs WHERE status IN ('SUCCEEDED','FAILED') AND callback_status='PENDING'")]
        for job_id in interrupted:
            _update_job(job_id, expect_status='RUNNING', status='FAILED', finished_at=_now(), error_code='INTERRUPTED',
                        error_message=INTERRUPTED_MESSAGE, retryable=1, callback_status='PENDING')
            logger.warning('document job %s was interrupted by a restart; marked FAILED', job_id)
        for job_id in queued:
            self._track(self._jobs.submit(run_job, job_id))
        for job_id in [*interrupted, *pending]:
            self._track(self._callbacks.submit(send_callback, job_id, self._stop))
        return {'interrupted': len(interrupted), 'requeued': len(queued), 'callbacks': len(pending)}

    def wait_idle(self, timeout: float = 30) -> bool:
        """테스트 · 종료용: 지금 걸려 있는 작업과 콜백이 모두 끝날 때까지 기다린다."""
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                pending = set(self._futures)
            if not pending:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            wait(pending, timeout=remaining)


runner = JobRunner()


# ---------------------------------------------------------------------------
# 라우터

router = APIRouter(prefix='/internal', tags=['internal'], dependencies=[Depends(require_internal_token)])


@router.post('/document-jobs', status_code=202)
def create_document_job(request: DocumentJobRequest):
    problems = validate_file_set(request.files)
    if problems:
        return _error(422, 'INVALID_FILE_SET', ' '.join(problems), details=problems)
    digest = hashlib.sha256(json.dumps(request.model_dump(), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    inserted, row = _insert_job(request, digest)
    if not inserted:
        if row['request_sha256'] != digest:
            return _error(409, 'JOB_ID_CONFLICT', '같은 jobId 로 다른 내용의 작업이 이미 접수되어 있습니다.')
        # 같은 요청의 재전송(BE 재시도 등): 다시 돌리지 않고 현재 상태를 돌려준다.
        return JSONResponse(status_code=200, content={**job_view(row), 'duplicate': True})
    runner.submit_job(request.jobId)
    return JSONResponse(status_code=202, content={'jobId': request.jobId, 'projectId': request.projectId,
                                                  'status': 'QUEUED', 'duplicate': False,
                                                  'statusUrl': f'/internal/document-jobs/{request.jobId}'})


@router.get('/document-jobs/{job_id}')
def read_document_job(job_id: str):
    row = get_job(job_id)
    if row is None:
        return _error(404, 'JOB_NOT_FOUND', '해당 jobId 의 작업이 없습니다.')
    return job_view(row)


@router.get('/document-jobs/{job_id}/chunks')
def read_document_job_chunks(job_id: str):
    row = get_job(job_id)
    if row is None:
        return _error(404, 'JOB_NOT_FOUND', '해당 jobId 의 작업이 없습니다.')
    result = json.loads(row['result_json']) if row['result_json'] else {}
    return {'jobId': job_id, 'projectId': row['project_id'], 'status': row['status'],
            'embedding': result.get('embedding'), 'chunks': list_chunks(job_id)}


@router.get('/projects/{project_id}/files/{file_id}/elements/{element_id}')
def read_element(project_id: str, file_id: str, element_id: str):
    """인용 원문 다시 열기: doc.json 에서 요소 하나를 꺼낸다(이미지면 S3 절대 키도 함께)."""
    if not re.fullmatch(_ID_PATTERN, project_id) or not re.fullmatch(_ID_PATTERN, file_id):
        return _error(422, 'INVALID_ID', 'projectId · fileId 형식이 올바르지 않습니다.')
    try:
        raw = storage_factory().get_bytes(parsed_key(project_id, file_id, 'doc.json'))
    except StorageConfigurationError as exc:
        return _error(503, 'STORAGE_NOT_CONFIGURED', str(exc))
    if raw is None:
        return _error(404, 'DOC_NOT_FOUND', '이 파일의 doc.json 이 아직 없습니다.')
    doc = json.loads(raw)
    element = next((item for item in doc.get('elements', []) if item.get('elementId') == element_id), None)
    if element is None:
        return _error(404, 'ELEMENT_NOT_FOUND', '해당 elementId 가 doc.json 에 없습니다.')
    asset_key = parsed_key(project_id, file_id, element['asset']) if element.get('asset') else None
    return {'projectId': project_id, 'fileId': file_id, 'fileType': doc.get('fileType'),
            'parserVersion': doc.get('parserVersion'), 'element': element, 'assetKey': asset_key}
