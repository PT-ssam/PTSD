"""프로젝트 원문 검색은 BE 내부 API에 위임한다."""

from __future__ import annotations

import os
import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator, Sequence
from itertools import islice, zip_longest
from typing import Literal, NotRequired, TypedDict
from uuid import UUID

import httpx

from ..file_jobs.embedding import embedding_provider
from .be_contract import QUOTE_MAX


class ChunkSearchResult(TypedDict):
    indexStatus: Literal['READY', 'PARTIAL', 'PENDING', 'FAILED', 'MODEL_MISMATCH']
    chunks: list[dict]
    failedFileIds: NotRequired[list[str]]
    fileErrors: NotRequired[list[dict[str, str]]]
    nextChunkId: NotRequired[str]


def search_project_chunks(project_id: str, query: str, *, job_id: str | None = None,
                          attempt_no: int | None = None, session_id: str | None = None, file_ids: Sequence[str] = (),
                          top_k: int = 8, client: httpx.Client | None = None) -> ChunkSearchResult:
    """파일 임베딩에 사용한 BGE-M3로 질의를 인코딩하고 BE에서 인용 근거를 조회한다."""
    project = str(project_id)
    if not project.isascii() or not project.isdecimal() or int(project) < 1 or not query.strip():
        raise ValueError('유효한 프로젝트 ID와 검색어가 필요합니다.')
    if (job_id is None) == (session_id is None):
        raise ValueError('작업 ID 또는 세션 ID 중 하나를 지정해야 합니다.')
    if attempt_no is not None and (job_id is None or type(attempt_no) is not int or not 1 <= attempt_no <= 2**31 - 1):
        raise ValueError('질문 생성 작업에는 양의 정수 시도 번호가 필요합니다.')
    if job_id is not None:
        scope = {'jobId': str(UUID(str(job_id)))}
        if attempt_no is not None:
            scope['attemptNo'] = attempt_no
    else:
        session = str(session_id)
        if not session.isascii() or not session.isdecimal() or int(session) < 1:
            raise ValueError('유효한 세션 ID가 필요합니다.')
        scope = {'sessionId': session}
    url, headers = _search_endpoint(project)
    provider = embedding_provider()
    vector = provider.embed([query.strip()])[0].vector
    body = {**scope, 'model': provider.model_id, 'queryEmbedding': list(vector), 'topK': top_k}
    if file_ids:
        body['fileIds'] = [str(file_id) for file_id in file_ids]
    return _search(url, headers, body, client)


_EVALUATION_EVIDENCE_LIMIT = 5


def evaluation_claim_evidence(project_id: str, session_id: str, sentences: list[str]
                              ) -> tuple[list[dict], list[list[int]], set[int]]:
    """답변 문장별로 BE 청크를 조회하고 인용 가능한 원문 구간만 반환한다."""
    evidence, per_sentence = [], []
    index = {}
    partial_sentences = set()
    with httpx.Client(trust_env=False) as client:
        for sentence_index, sentence in enumerate(sentences):
            result = search_project_chunks(project_id, sentence, session_id=session_id,
                                           top_k=_EVALUATION_EVIDENCE_LIMIT, client=client)
            if result['indexStatus'] not in ('READY', 'PARTIAL'):
                raise ValueError(f"BE evaluation evidence index: {result['indexStatus']}")
            if result['indexStatus'] == 'PARTIAL':
                partial_sentences.add(sentence_index)
            picked = []
            for key, ref in _evaluation_candidates(result['chunks']):
                if key not in index:
                    index[key] = len(evidence)
                    evidence.append(ref)
                picked.append(index[key])
            per_sentence.append(picked)
    return evidence, per_sentence, partial_sentences


def _evaluation_candidates(chunks: list[dict]) -> list[tuple[tuple[str, str, str], dict]]:
    # 각 청크의 첫 인용부터 순회한 뒤 RFP·제안서 몫을 먼저 확보한다.
    ranked = {}
    for group in zip_longest(*(_evaluation_sources(chunk) for chunk in chunks)):
        for ref in group:
            if ref is not None:
                key = (ref['file_id'], ref['element_id'], ref['quote'])
                ranked.setdefault(key, ref)

    selected = set()
    for file_type, limit in (('RFP', 2), ('PROPOSAL', 3)):
        selected.update(islice((key for key, ref in ranked.items() if ref['source_type'] == file_type), limit))
    for key in ranked:
        if len(selected) == _EVALUATION_EVIDENCE_LIMIT:
            break
        selected.add(key)
    return [(key, ref) for key, ref in ranked.items() if key in selected]


def _evaluation_sources(chunk: dict) -> Iterator[dict]:
    text = chunk['text']
    for ref in chunk['sourceRefs']:
        span = ref['textRange']
        start, end = span['start'], span['end']
        if not 0 <= start < end <= len(text):
            continue
        source = _cited_ref(str(chunk['fileId']), chunk['fileType'],
                            {**ref, 'sectionPath': chunk['sectionPath']}, text[start:end].strip())
        if source['quote']:
            yield {**source, 'be_chunk_id': chunk['chunkId']}


def citation_chunks(project_id: str, job_id: str, attempt_no: int, file_ids: Sequence[str],
                    *, client: httpx.Client) -> list[dict]:
    """현재 작업이 제출한 파일의 인용 후보를 페이지 끝까지 읽는다."""
    url, headers = _search_endpoint(project_id)
    after = 0
    chunks = []
    while True:
        data = _search(url, headers, {'jobId': job_id, 'attemptNo': attempt_no, 'fileIds': list(file_ids),
                                     'afterChunkId': str(after)}, client)
        # 정확 인용의 출처가 유일한지 확인하려면 요청한 파일 전체가 필요하다.
        if data['indexStatus'] != 'READY':
            raise ValueError(f"BE evidence index: {data['indexStatus']}")
        chunks.extend(data['chunks'])
        cursor = data.get('nextChunkId')
        if cursor is None:
            return chunks
        if not isinstance(cursor, str) or not cursor.isascii() or not cursor.isdecimal() or int(cursor) <= after:
            raise ValueError('BE 인용 커서가 앞으로 이동하지 않았습니다.')
        after = int(cursor)


def _search_endpoint(project_id: str) -> tuple[str, dict[str, str]]:
    base = os.environ.get('PTSSAM_BE_BASE_URL', '').strip().rstrip('/')
    token = (os.environ.get('DOCUMENT_JOB_CALLBACK_TOKEN', '').strip()
             or os.environ.get('PTSSAM_BE_CALLBACK_TOKEN', '').strip())
    if not base or not token:
        raise ValueError('BE 내부 주소와 AI 서비스 토큰이 필요합니다.')

    headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
    return f'{base}/api/internal/project/{project_id}/chunks/search', headers


def _search(url: str, headers: dict[str, str], body: dict, client: httpx.Client | None) -> ChunkSearchResult:
    if client is not None:
        response = client.post(url, json=body, headers=headers, timeout=5.0)
    else:
        response = httpx.post(url, json=body, headers=headers, timeout=5.0, trust_env=False)
    response.raise_for_status()
    payload = response.json()
    data = payload.get('data') if isinstance(payload, dict) else None
    if (not isinstance(data, dict) or data.get('indexStatus') not in ('READY', 'PARTIAL', 'PENDING', 'FAILED', 'MODEL_MISMATCH')
            or not isinstance(data.get('chunks'), list)):
        raise ValueError('BE 청크 검색 응답 형식이 일치하지 않습니다.')
    return data


_PAGE_MARKER = re.compile(r"(?<!\S)\[p\.(\d+)\](?!\S)")
_NUMBERED_ELEMENT = re.compile(r"e(\d+)")
_MARKDOWN_HEADING = re.compile(r"^#{1,6}[ \t]+([^\n]+)\n")
_NUMBER_START = re.compile(r"(?:[.,]\d|\d)")
_NUMBER_CONTINUATION = re.compile(r"^(?:\d|[.,]\d|[%％]|[/／]\s*\d)")
_MARKDOWN_PREFIX = re.compile(r"(?m)^[ \t]*(?:- |\[그림\] )")
_FRACTION_PREFIX = re.compile(r"[/／]\s*$")


def citation_runs(chunks: list[dict]) -> list[tuple[str, str, list[int], list[dict]]]:
    """파일별 원문 조각을 요소 순서로 연결하고, 인용할 수 없는 간격은 끊는다."""
    by_file = defaultdict(list)
    for chunk in chunks:
        by_file[str(chunk['fileId'])].append(chunk)

    runs = []
    for file_id, entries in by_file.items():
        parts, starts, refs = [], [], []
        end = 0
        previous = None
        for chunk in sorted(entries, key=lambda value: value['chunkOrder']):
            for ref in sorted(chunk['sourceRefs'], key=lambda value: value['textRange']['start']):
                span = ref['textRange']
                start, stop = span['start'], span['end']
                if not 0 <= start < stop <= len(chunk['text']):
                    continue
                exact = chunk['text'][start:stop].strip()
                if not exact:
                    continue
                # 생략된 제목·이미지나 잘린 동일 요소를 건너뛰어 새 원문을 만들지 않는다.
                number = _NUMBERED_ELEMENT.fullmatch(ref['elementId'])
                element_no = int(number[1]) if number else None
                split_number = bool(parts and element_no is not None and element_no == previous
                                    and _number_crosses_split(parts[-1], exact))
                if parts and (element_no is None or previous is None or element_no != previous + 1):
                    refs[-1]['endsInSplitNumber'] = split_number
                    runs.append((file_id, '\n'.join(parts), starts, refs))
                    parts, starts, refs = [], [], []
                    end = 0
                starts.append(end)
                parts.append(exact)
                refs.append({**ref, 'sectionPath': chunk['sectionPath'], 'length': len(exact),
                             'startsInSplitNumber': split_number})
                end += len(exact) + 1
                previous = element_no
        if parts:
            runs.append((file_id, '\n'.join(parts), starts, refs))
    return runs


def _number_crosses_split(left: str, right: str) -> bool:
    return bool(
        left[-1].isdigit() and _NUMBER_CONTINUATION.match(right)
        or left[-1] in "+−-" and _NUMBER_START.match(right)
        or right[0].isdigit() and (left[-1] in ".," or re.search(r"\d[/／]$", left))
    )


def _citation_groups(quote: str) -> list[tuple[int | None, list[str], str]]:
    groups = []
    fragments = _PAGE_MARKER.split(quote.strip())
    for index in range(0, len(fragments), 2):
        page = int(fragments[index - 1]) if index else None
        fragment = fragments[index].strip()
        # 제목은 청크 원문에 없고 sectionPath에만 남으므로 문맥 조건으로 사용한다.
        headings = []
        while heading := _MARKDOWN_HEADING.match(fragment):
            headings.append(heading[1].strip())
            fragment = fragment[heading.end():].lstrip()
        content = _MARKDOWN_PREFIX.sub('', fragment).strip()
        if content:
            groups.append((page, headings, content))
        elif page is not None:
            return []
    return groups


def find_cited_sources(runs: list[tuple[str, str, list[int], list[dict]]], quote: str, file_type: str) -> list[dict]:
    """문구가 성립하는 파일 위치가 하나일 때만 겹치는 요소별 원문을 반환한다."""
    groups = _citation_groups(quote)
    if not groups:
        return []
    pattern = re.compile(r"\s+".join(f"({_citation_pattern(text)})" for _, _, text in groups))
    found = None
    for file_id, text, starts, refs in runs:
        for match in pattern.finditer(text):
            pieces = []
            for group, (page, headings, fragment) in enumerate(groups, start=1):
                start, end = match.span(group)
                if _NUMBER_START.match(fragment) and _FRACTION_PREFIX.search(text[:start]):
                    break
                matched = _matching_refs(text, starts, refs, start, end)
                if not matched or any(not _matches_citation_context(ref, page, headings) for ref, _ in matched):
                    break
                pieces.extend(matched)
            else:
                if found is not None:
                    return []
                found = [_cited_ref(file_id, file_type, ref, excerpt) for ref, excerpt in pieces]
    return found if found and all(ref['quote'] for ref in found) else []


def _matches_citation_context(ref: dict, page: int | None, headings: list[str]) -> bool:
    loc = ref['loc']
    return ((page is None or (loc.get('logical_page') or loc.get('page')) == page)
            and (not headings or ref['sectionPath'][-len(headings):] == headings))


def _citation_pattern(quote: str) -> str:
    prefix = r"(?<![\w.,+%％/／−-])" if _NUMBER_START.match(quote) else r"(?<!\w)" if quote[0].isalnum() else ""
    suffix = r"(?!\w|[.,]\d|\s*(?:[/／]\s*\d|[%％]))" if quote[-1].isdigit() else r"(?!\w)" if quote[-1].isalnum() else ""
    if len(quote) > 1 and quote[-1] in ".," and quote[-2].isdigit():
        suffix = r"(?!\d)"
    return prefix + r"\s+".join(map(re.escape, quote.split())) + suffix


def _matching_refs(text: str, starts: list[int], refs: list[dict], start: int, end: int
                   ) -> list[tuple[dict, str]]:
    matched = []
    for index in range(bisect_right(starts, start) - 1, bisect_right(starts, end - 1)):
        ref = refs[index]
        ref_start, ref_end = starts[index], starts[index] + ref['length']
        if ((start <= ref_start and ref.get('startsInSplitNumber'))
                or (end >= ref_end and ref.get('endsInSplitNumber'))):
            return []
        excerpt = text[max(start, ref_start):min(end, ref_end)].strip()
        if excerpt:
            matched.append((ref, excerpt))
    return matched


def _cited_ref(file_id: str, file_type: str, ref: dict, excerpt: str) -> dict:
    loc, element = ref['loc'], ref['elementId']
    return {'file_id': file_id, 'source_type': file_type, 'element_id': element,
            'locator': _source_locator(loc, element), 'page': loc.get('page'), 'logical_page': loc.get('logical_page'),
            'bbox': loc.get('bbox'), 'section': ' > '.join(ref['sectionPath']), 'quote': _quote_within_limit(excerpt)}


def _quote_within_limit(quote: str) -> str:
    if len(quote) <= QUOTE_MAX:
        return quote
    # 빈칸으로 구분된 백분율·분수도 중간에서 자르지 않는다.
    for boundary in reversed(list(re.finditer(r"\S(?=\s)", quote[:QUOTE_MAX + 1]))):
        end = boundary.end()
        if quote[end - 1] not in "/／" and not re.match(r"\s*[%％/／]", quote[end:]):
            return quote[:end]
    return ""


def _source_locator(loc: dict, element: str) -> str:
    if loc.get("sheet") is not None:
        return f"sheet:{loc['sheet']}!{loc['cellRange']}" if loc.get("cellRange") else f"sheet:{loc['sheet']}"
    for key in ("slide", "page"):
        if loc.get(key) is not None:
            return f"{key}:{loc[key]}"
    return loc.get("locator") or element
