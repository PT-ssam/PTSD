"""질문 근거를 BE 원문 청크에서 가져온다(PTSD-269). PTSSAM_BE_CHUNK_SEARCH_ENABLED=on 일 때만.

왜: AI 서버가 파일을 따로 잘라 만든 인용은 BE 원문과 형식이 달라서, 결과를 보내기 직전에 BE 원문에서 다시 찾으면
23~47%가 못 찾아 버려졌다(12/1 dev 측정). 근거 후보와 문서 검색을 처음부터 BE 청크에서 가져오면 인용이 곧 BE 원문이고
위치(파일·쪽·요소)도 BE 기준이라 다시 찾을 필요가 없다.

BE 검색 API 는 진행 중인 작업·회차에만 열린다(BE FileChunkSearchRepository).
  초안 작업(분석)  {project_id, job_id}                  attempt_no 없음
  위원 작업        {project_id, job_id, attempt_no}
  회차             {project_id, session_id}               (다음 단계)
BE 는 제출 파일이 모두 적재된 뒤에 초안 작업을 보내므로 분석 시작 때 원문이 준비돼 있다.

검색 결과 ref = be_chunk_search._cited_ref 모양 + be_chunk_id:
  {file_id(BE), source_type, element_id, locator, page, logical_page, bbox, section, quote, be_chunk_id}
BE 검색이 실패하거나 색인이 준비되지 않았으면 fallback(로컬 벡터 검색)을 쓴다 — 그 ref 는 be_chunk_id 가 없어서
위원 작업 출력 때 예전처럼 BE 원문에서 다시 찾는다.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from . import be_chunk_search
from .agent_loop import flag_on

logger = logging.getLogger('ptssam.be_evidence')

Search = Callable[[str, str, int], list]
READY_STATES = ('READY', 'PARTIAL')
EVIDENCE_TYPES = ('RFP', 'PROPOSAL')
# BE 청크는 문서 요소 단위라 제목·표 칸처럼 짧은 것이 많다(12/1 dev: RFP·제안서 청크의 약 27%가 20자 미만).
# 짧은 조각만 근거로 받으면 위원이 맥락 없이 질문하게 되므로 더 많이 받아 짧은 것을 뒤로 뺀다.
MIN_QUOTE_CHARS = 20
OVERSAMPLE = 3

_client = None
_client_lock = threading.Lock()


def enabled() -> bool:
    return flag_on('PTSSAM_BE_CHUNK_SEARCH_ENABLED')


def is_native(ref: dict | None) -> bool:
    return bool((ref or {}).get('be_chunk_id'))


def scope_from_request(body: dict, *, attempt_no: int | None = None) -> dict | None:
    """BE 작업 본문(files[{fileId, fileType}], projectId, jobId) → 검색 범위. 근거 파일이 없으면 None."""
    files: dict[str, list[str]] = {}
    for item in body.get('files') or []:
        kind = str(item.get('fileType') or '').upper()
        if kind in EVIDENCE_TYPES and item.get('fileId') is not None:
            files.setdefault(kind, []).append(str(item['fileId']))
    if not files or body.get('projectId') is None or not body.get('jobId'):
        return None
    return {'project_id': str(body['projectId']), 'job_id': str(body['jobId']), 'attempt_no': attempt_no,
            'files': files}


def chunk_ref(chunk: dict) -> dict | None:
    """BE 청크 하나 → 근거 ref. 첫 sourceRef 의 위치를 쓰고, 인용은 청크 원문(계약 길이 안에서 자름)."""
    refs = chunk.get('sourceRefs') or []
    text = str(chunk.get('text') or '').strip()
    if not refs or not text or not isinstance(refs[0], dict) or 'loc' not in refs[0]:
        return None
    source = {**refs[0], 'elementId': refs[0].get('elementId') or str(chunk.get('chunkId') or ''),
              'sectionPath': list(chunk.get('sectionPath') or [])}
    ref = be_chunk_search._cited_ref(str(chunk['fileId']), str(chunk['fileType']), source, text)
    if not ref['quote']:
        return None
    return {**ref, 'be_chunk_id': str(chunk.get('chunkId') or '')}


def _shared_client():
    global _client
    with _client_lock:
        if _client is None:
            import httpx
            _client = httpx.Client(trust_env=False)
        return _client


def make_search(scope: dict, fallback: Search | None = None, *, client=None) -> Search:
    """(query, source_type '' | RFP | PROPOSAL, limit) → BE 원문 근거 ref 목록. search.be_native = True."""
    def search(query: str, source_type: str, limit: int) -> list[dict]:
        kinds = [source_type] if source_type else list(EVIDENCE_TYPES)
        file_ids = [fid for kind in kinds for fid in scope['files'].get(kind, [])]
        if not file_ids or not query.strip():
            return []
        try:
            result = be_chunk_search.search_project_chunks(
                scope['project_id'], query[:2000], job_id=scope.get('job_id'), attempt_no=scope.get('attempt_no'),
                session_id=scope.get('session_id'), file_ids=file_ids, top_k=max(1, min(int(limit) * OVERSAMPLE, 20)),
                client=client or _shared_client())
            if result['indexStatus'] not in READY_STATES:
                raise RuntimeError(f"index {result['indexStatus']}")
        except Exception as exc:
            if fallback is None:
                raise
            logger.warning('BE evidence search failed (%s: %s); using local vectors', type(exc).__name__, exc)
            return fallback(query, source_type, limit)
        refs = [ref for ref in map(chunk_ref, result['chunks'])
                if ref and (not source_type or ref['source_type'] == source_type)]
        # 점수 순서는 지키되, 충분히 긴 근거를 먼저 채우고 모자라면 짧은 것으로 채운다.
        long_refs = [ref for ref in refs if len(ref['quote']) >= MIN_QUOTE_CHARS]
        short_refs = [ref for ref in refs if len(ref['quote']) < MIN_QUOTE_CHARS]
        return (long_refs + short_refs)[:limit]
    search.be_native = True
    return search
