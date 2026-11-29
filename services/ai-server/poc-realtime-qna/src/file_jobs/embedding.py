"""파일 단위 임베딩. 추론 위치와 관계없이 동일한 근거와 1024차원 벡터를 반환한다."""
from __future__ import annotations

import hashlib
import os
import re

from ..ai_eval.embeddings import BGEM3Provider, EmbeddingConfigurationError

MAX_CHUNK_CHARS = 2000
MAX_SEARCH_BODY_CHARS = 2 * MAX_CHUNK_CHARS
MAX_SECTION_CONTEXT_CHARS = MAX_CHUNK_CHARS - 1
EMBED_BATCH_SIZE = 32
TABLE_RULE = re.compile(r"^\|(?:\s*:?-{3,}:?\s*\|)+\s*$")


def embedding_provider():
    # 파일 임베딩의 목적지만 바꾼다. legacy의 LLM·추론 서비스 설정과 독립적이다.
    mode = os.environ.get("FILE_EMBEDDING_PROVIDER", "local").strip().lower()
    if mode == "local":
        return BGEM3Provider()
    if mode == "remote":
        from ..ai_eval.inference_client import InferenceClient
        url = os.environ.get("FILE_EMBEDDING_URL", "").strip()
        token = os.environ.get("FILE_EMBEDDING_TOKEN", "").strip()
        if not url or not token:
            raise EmbeddingConfigurationError("remote requires FILE_EMBEDDING_URL and FILE_EMBEDDING_TOKEN")
        # 원격 호출 실패는 워커에서 파일 단위로 재시도한다.
        return InferenceClient(base_url=url, token=token, embedding_retries=0)
    raise EmbeddingConfigurationError(f"Unknown FILE_EMBEDDING_PROVIDER: {mode}")


def _table_parts(text: str, limit: int) -> list[tuple[str, str]] | None:
    """행 경계로 자르고, 뒤 청크의 반복 헤더는 검색 입력에만 붙인다."""
    if len(text) <= limit:
        return None
    lines = text.split("\n")
    rule = next((i for i, line in enumerate(lines) if TABLE_RULE.match(line.strip())), None)
    if rule is None or rule == 0:
        return None
    first_head = "\n".join(lines[:rule + 1])
    repeat_head = first_head if len(first_head) <= limit // 2 else "\n".join(lines[rule - 1:rule + 1])
    if len(first_head) >= limit - 1 or len(repeat_head) > limit // 2:
        return None
    parts, head, rows = [], first_head, []

    def flush():
        nonlocal head, rows
        search_text = "\n".join([head] + rows)
        quote = "\n".join(rows) if parts else search_text
        parts.append((quote, search_text))
        head, rows = repeat_head, []

    for line in lines[rule + 1:]:
        room = limit - len(head) - 1
        if rows and len("\n".join(rows + [line])) > room:
            flush()
            room = limit - len(head) - 1
        while len(line) > room:
            rows.append(line[:max(room, 1)])
            line = line[max(room, 1):]
            flush()
            room = limit - len(head) - 1
        rows.append(line)
    if rows or not parts:
        flush()
    return parts


def table_pieces(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str] | None:
    parts = _table_parts(text, limit)
    return [search for _, search in parts] if parts is not None else None


def figure_values(analysis: dict, *, limit: int | None = None) -> str:
    """그림에서 읽은 수치·표를 검색 입력에서 식별할 수 있게 표시한다."""
    data = analysis.get("data") or {}
    lines = [f"{kv.get('key')}: {kv.get('value')}" for kv in data.get("key_values") or []
             if kv.get("key") or kv.get("value")]
    table = data.get("table") or {}
    rows = ([table["header"]] if table.get("header") else []) + (table.get("rows") or [])
    lines += [" | ".join(cell or "" for cell in row) for row in rows if any(row)]
    header = "[그림에서 읽은 값]"
    if limit is not None:
        # 길이 제한에 걸린 값이나 표 행은 통째로 뺀다. 숫자를 중간에서 자르지 않는다.
        remaining = limit - len(header)
        kept = []
        for line in lines:
            width = 1 + len(line)
            if width <= remaining:
                kept.append(line)
                remaining -= width
        lines = kept
    return "\n".join([header, *lines]) if lines else ""


def _element_parts(text: str, kind: str, analysis: dict) -> list[tuple[str, str]]:
    if kind == "table" and (table := _table_parts(text, MAX_CHUNK_CHARS)) is not None:
        return table
    context = ""
    if kind == "figure":
        # 그림 캡션 뒤에 붙일 문맥은 구조화 수치의 자리를 먼저 확보한다.
        context_limit = MAX_CHUNK_CHARS - 1
        values = figure_values(analysis, limit=context_limit)
        description_limit = max(0, context_limit - len(values) - bool(values))
        description = "\n".join(filter(None, [analysis.get("title"), analysis.get("description")]))
        context = "\n".join(filter(None, [description[:description_limit].rstrip(), values]))
    return [(piece, "\n".join(filter(None, [piece.strip(), context]))) for piece in
            (text[i:i + MAX_CHUNK_CHARS] for i in range(0, len(text), MAX_CHUNK_CHARS))]


def _document_chunks(doc: dict, file_id: str) -> list[tuple[dict, list[str]]]:
    is_presentation = doc["source"].get("format") in {"ppt", "pptx"}
    chunks = []
    chunk = None
    search_parts = []
    search_length = 0
    current_group = None
    for element in doc["elements"]:
        kind = element["type"]
        figure = element.get("figure") or {}
        analysis = figure.get("analysis") or {}
        if kind in {"toc", "heading"} or analysis.get("rag_exclude"):
            continue
        # doc.json이 채택한 판독 결과를 인용하되, 검색에 덧붙인 텍스트는 저장하지 않는다.
        text = element.get("text") or ""
        element_id = element["id"]
        loc = element.get("loc") or {}
        sections = element.get("section_path") or []
        slide = loc.get("slide") if is_presentation else None
        group = ("slide", slide, tuple(sections)) if slide is not None else ("element", element_id)
        for index, (quote, search_text) in enumerate(_element_parts(text, kind, analysis)):
            excerpt = quote.strip()
            if not excerpt:
                continue
            search_text = search_text.strip()
            # 슬라이드에 그림이 몰리면 인용 원문이 짧아도 검색 입력이 커질 수 있다.
            if (chunk is None or current_group != group
                    or len(chunk["text"]) + 1 + len(excerpt) > MAX_CHUNK_CHARS
                    or search_length + 1 + len(search_text) > MAX_SEARCH_BODY_CHARS):
                chunk = {
                    "chunkId": f"{file_id}:{element_id}#{index}",
                    "text": "",
                    "sectionPath": sections,
                    "sourceRefs": [],
                }
                search_parts = []
                search_length = 0
                chunks.append((chunk, search_parts))
                current_group = group

            search_length += len(search_text) + bool(search_parts)
            search_parts.append(search_text)
            if chunk["text"]:
                chunk["text"] += "\n"
            start = len(chunk["text"])
            chunk["text"] += excerpt
            ref = {
                "elementId": element_id,
                "loc": loc,
                "textRange": {"start": start, "end": len(chunk["text"])},
            }
            if asset := figure.get("asset"):
                ref["asset"] = asset
            chunk["sourceRefs"].append(ref)
    return chunks


def embed_document(doc: dict, *, project_id: str, file_id: str) -> dict:
    chunks = _document_chunks(doc, file_id)
    if not chunks:
        raise ValueError("No searchable text in parsed document")

    provider = embedding_provider()
    for start in range(0, len(chunks), EMBED_BATCH_SIZE):
        batch = chunks[start:start + EMBED_BATCH_SIZE]
        search_texts = [
            "\n".join(filter(None, [" > ".join(chunk["sectionPath"])[:MAX_SECTION_CONTEXT_CHARS].rstrip(), *parts]))
            for chunk, parts in batch
        ]
        vectors = provider.embed(search_texts)
        for (chunk, _), search_text, item in zip(batch, search_texts, vectors, strict=True):
            # 해시는 모델에 보낸 검색 입력을 검증한다. 저장하는 text는 인용 원문이다.
            digest = hashlib.sha256(search_text.encode()).hexdigest()
            if item.content_sha256 != digest:
                raise ValueError("Embedding response does not match the requested text")
            chunk.update(contentSha256=digest, vector=list(item.vector))
    return {"schema": "ptssam.embedding/v2",
            "projectId": project_id, "fileId": file_id, "sourceSha256": doc["source"]["sha256"],
            "model": provider.model_id, "dimensions": provider.dimensions,
            "chunks": [chunk for chunk, _ in chunks]}
