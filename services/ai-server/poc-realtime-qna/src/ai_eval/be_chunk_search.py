"""프로젝트 원문 검색은 BE 내부 API에 위임한다."""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Literal, TypedDict
from uuid import UUID

import httpx

from ..file_jobs.embedding import embedding_provider


class ChunkSearchResult(TypedDict):
    indexStatus: Literal['READY', 'PENDING', 'FAILED', 'MODEL_MISMATCH']
    chunks: list[dict]


def search_project_chunks(project_id: str, query: str, *, job_id: str | None = None,
                          session_id: str | None = None, file_ids: Sequence[str] = (),
                          top_k: int = 8, client: httpx.Client | None = None) -> ChunkSearchResult:
    """파일 임베딩에 사용한 BGE-M3로 질의를 인코딩하고 BE에서 인용 근거를 조회한다."""
    project = str(project_id)
    if not project.isascii() or not project.isdecimal() or int(project) < 1 or not query.strip():
        raise ValueError('유효한 프로젝트 ID와 검색어가 필요합니다.')
    if (job_id is None) == (session_id is None):
        raise ValueError('초안 작업 ID 또는 진행 중인 세션 ID 중 하나를 지정해야 합니다.')
    if job_id is not None:
        scope = {'jobId': str(UUID(str(job_id)))}
    else:
        session = str(session_id)
        if not session.isascii() or not session.isdecimal() or int(session) < 1:
            raise ValueError('유효한 세션 ID가 필요합니다.')
        scope = {'sessionId': session}
    base = os.environ.get('PTSSAM_BE_BASE_URL', '').strip().rstrip('/')
    token = (os.environ.get('DOCUMENT_JOB_CALLBACK_TOKEN', '').strip()
             or os.environ.get('PTSSAM_BE_CALLBACK_TOKEN', '').strip())
    if not base or not token:
        raise ValueError('BE 내부 주소와 AI 서비스 토큰이 필요합니다.')

    provider = embedding_provider()
    vector = provider.embed([query.strip()])[0].vector
    body = {**scope, 'model': provider.model_id, 'queryEmbedding': list(vector), 'topK': top_k}
    if file_ids:
        body['fileIds'] = [str(file_id) for file_id in file_ids]

    headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
    url = f'{base}/api/internal/project/{project}/chunks/search'
    if client is not None:
        response = client.post(url, json=body, headers=headers, timeout=5.0)
    else:
        response = httpx.post(url, json=body, headers=headers, timeout=5.0, trust_env=False)
    response.raise_for_status()
    payload = response.json()
    data = payload.get('data') if isinstance(payload, dict) else None
    if (not isinstance(data, dict) or data.get('indexStatus') not in ('READY', 'PENDING', 'FAILED', 'MODEL_MISMATCH')
            or not isinstance(data.get('chunks'), list)):
        raise ValueError('BE 청크 검색 응답 형식이 일치하지 않습니다.')
    return data
