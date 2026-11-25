"""파일 단위 임베딩. 추론 위치와 관계없이 동일한 근거와 1024차원 벡터를 반환한다."""
from __future__ import annotations

import hashlib
import os
import re

from ..ai_eval.embeddings import BGEM3Provider, EmbeddingConfigurationError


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
        return InferenceClient(base_url=url, token=token)
    raise EmbeddingConfigurationError(f"Unknown FILE_EMBEDDING_PROVIDER: {mode}")


CHUNK_CHARS = 2000
TABLE_RULE = re.compile(r"^\|(?:\s*:?-{3,}:?\s*\|)+\s*$")


def table_pieces(text: str, limit: int = CHUNK_CHARS) -> list[str] | None:
    """긴 마크다운 표를 행 경계로 나누고, 이어지는 조각마다 머리(제목·컬럼명·구분선)를 반복한다.
    표 형식이 아니거나 한 조각에 들어가면 None (기존 글자 수 자르기 그대로)."""
    if len(text) <= limit:
        return None
    lines = text.split("\n")
    rule = next((i for i, line in enumerate(lines) if TABLE_RULE.match(line.strip())), None)
    if rule is None or rule == 0:
        return None
    first_head = "\n".join(lines[:rule + 1])
    if len(first_head) > limit // 2:                # 제목·양식 칸이 길면 첫 조각만 전체, 나머지는 컬럼명 줄·구분선만
        repeat_head = "\n".join(lines[rule - 1:rule + 1])
    else:
        repeat_head = first_head
    if len(repeat_head) > limit // 2:               # 컬럼명 줄 자체가 너무 길면 반복하지 않음
        return None
    pieces, head, rows = [], first_head, []

    def flush():
        nonlocal head, rows
        pieces.append("\n".join([head] + rows))
        head, rows = repeat_head, []

    for line in lines[rule + 1:]:
        room = limit - len(head) - 1
        if rows and len("\n".join(rows + [line])) > room:
            flush()
            room = limit - len(head) - 1
        while len(line) > room:                     # 한 행이 한 조각보다 길면 그 행만 글자 수로 나눔
            rows.append(line[:max(room, 1)])
            line = line[max(room, 1):]
            flush()
            room = limit - len(head) - 1
        rows.append(line)
    if rows or not pieces:
        flush()
    return pieces


def figure_values(analysis: dict) -> str:
    """그림 분석이 이미지에서 읽은 수치(key_values)와 표 이미지의 행. 원문 글자와 구분되게 표시를 붙인다."""
    data = analysis.get("data") or {}
    lines = [f"{kv.get('key')}: {kv.get('value')}" for kv in data.get("key_values") or []
             if kv.get("key") or kv.get("value")]
    table = data.get("table") or {}
    rows = ([table["header"]] if table.get("header") else []) + (table.get("rows") or [])
    lines += [" | ".join(cell or "" for cell in row) for row in rows if any(row)]
    return "[그림에서 읽은 값]\n" + "\n".join(lines) if lines else ""


def embed_document(doc: dict, *, project_id: str, file_id: str) -> dict:
    provider = embedding_provider()
    chunks = []
    for element in doc["elements"]:
        kind = element["type"]
        figure = element.get("figure") or {}
        analysis = figure.get("analysis") or {}
        if kind in {"toc", "heading"} or analysis.get("rag_exclude"):
            continue
        text = element.get("text") or ""
        if kind == "figure":
            text = "\n".join(filter(None, [analysis.get("title"), analysis.get("description"), text,
                                            figure_values(analysis)]))
        sections = element.get("section_path") or []
        pieces = table_pieces(text) if kind == "table" else None
        if pieces is None:
            pieces = [text[start:start + CHUNK_CHARS] for start in range(0, len(text), CHUNK_CHARS)]
        for index, piece in enumerate(pieces):
            excerpt = piece.strip()
            if not excerpt:
                continue
            chunks.append({
                "chunkId": f"{file_id}:{element['id']}#{index}",
                "elementId": element["id"], "loc": element.get("loc") or {},
                "asset": figure.get("asset"), "sectionPath": sections,
                "text": "\n".join(filter(None, [" > ".join(sections), excerpt])),
            })

    if not chunks:
        raise ValueError("No searchable text in parsed document")
    for start in range(0, len(chunks), 32):
        batch = chunks[start:start + 32]
        vectors = provider.embed([chunk["text"] for chunk in batch])
        for chunk, item in zip(batch, vectors, strict=True):
            digest = hashlib.sha256(chunk["text"].encode()).hexdigest()
            if item.content_sha256 != digest:
                raise ValueError("Embedding response does not match the requested text")
            chunk.update(contentSha256=digest, vector=list(item.vector))
    return {"projectId": project_id, "fileId": file_id, "sourceSha256": doc["source"]["sha256"],
            "model": provider.model_id, "dimensions": provider.dimensions, "chunks": chunks}
