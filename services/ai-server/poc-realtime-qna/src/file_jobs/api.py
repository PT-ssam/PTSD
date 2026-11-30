"""Internal per-file dispatch and status endpoints."""
import hmac
import os
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from pydantic import BaseModel, ConfigDict, Field

from ..ai_eval.document_jobs import DocumentFile, InternalAuthError
from .keys import document_key, retry_document_key, valid_document_key
from . import store

ID = r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'


def dispatch_token():
    return os.getenv('DOCUMENT_JOB_DISPATCH_TOKEN') or os.getenv('PTSSAM_INTERNAL_TOKEN', '')


def authorize(request: Request):
    expected = dispatch_token()
    if not expected:
        raise InternalAuthError(503, 'TOKEN_NOT_CONFIGURED', 'Dispatch token is missing.')
    scheme, _, token = request.headers.get('authorization', '').partition(' ')
    if scheme.lower() != 'bearer' or not hmac.compare_digest(token.encode(), expected.encode()):
        raise InternalAuthError(401, 'UNAUTHORIZED', 'Valid Bearer credentials required.')


router = APIRouter(prefix='/internal', dependencies=[Depends(authorize)])


class ParsingRequest(DocumentFile):
    jobId: str = Field(pattern=ID)
    projectId: str = Field(pattern=ID)
    docJsonKey: str | None = None


class EmbeddingRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    jobId: str = Field(pattern=ID)
    projectId: str = Field(pattern=ID)
    fileId: str = Field(pattern=ID)
    docJsonKey: str | None = None


def error(status, code):
    return JSONResponse(status_code=status, content={'error': {'code': code}})


def submit(kind, request):
    try:
        # 기존 Redis의 파싱 접수 본문에는 이 필드가 없다. 재전송 시 같은 본문으로 비교한다.
        exclude = {'docJsonKey'} if request.docJsonKey is None else None
        row, duplicate, conflict = store.enqueue(kind, request.model_dump(exclude=exclude))
    except RedisError:
        return error(503, 'JOB_STORE_UNAVAILABLE')
    if conflict:
        return error(409, 'JOB_ID_CONFLICT')
    return {**store.view(row), 'duplicate': duplicate, 'statusUrl': f'/internal/{kind}/{request.jobId}'}


@router.post('/file-parsing-jobs', status_code=202)
def parse(request: ParsingRequest):
    if request.docJsonKey is not None:
        try:
            job_id = str(UUID(request.jobId))
        except ValueError:
            return error(422, 'INVALID_DOC_KEY')
        if request.docJsonKey != retry_document_key(request.projectId, request.fileId, request.storageKey, job_id):
            return error(422, 'INVALID_DOC_KEY')
    return submit('file-parsing-jobs', request)


@router.post('/file-embedding-jobs', status_code=202)
def embed(request: EmbeddingRequest):
    key = request.docJsonKey if request.docJsonKey is not None else document_key(request.projectId, request.fileId)
    if not valid_document_key(request.projectId, request.fileId, key):
        return error(422, 'INVALID_DOC_KEY')
    return submit('file-embedding-jobs', request.model_copy(update={'docJsonKey': key}))


def status(kind, job_id):
    try:
        row = store.read(kind, job_id)
    except RedisError:
        return error(503, 'JOB_STORE_UNAVAILABLE')
    return store.view(row) if row else error(404, 'JOB_NOT_FOUND')


@router.get('/file-parsing-jobs/{job_id}')
def parse_status(job_id: str):
    return status('file-parsing-jobs', job_id)


@router.get('/file-embedding-jobs/storage-capability', status_code=204)
def storage_capability():
    return Response(status_code=204)


@router.get('/file-embedding-jobs/{job_id}')
def embed_status(job_id: str):
    return status('file-embedding-jobs', job_id)


@router.post('/document-jobs', status_code=503)
def project_dispatch():
    # BE treats a 4xx on first dispatch as terminal. Leave acceptance unconfirmed
    # until project-level orchestration has its own consumer.
    return error(503, 'PROJECT_JOB_DISPATCH_DISABLED')
