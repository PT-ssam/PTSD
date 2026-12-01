"""파일 단위 임베딩. 추론 위치와 관계없이 동일한 근거와 1024차원 벡터를 반환한다."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct

from ..ai_eval.embeddings import BGEM3Provider, EmbeddingConfigurationError

MAX_CHUNK_CHARS = 2000
# 조직 develop(c0bda81): 검색 입력 상한 · 섹션 경로 상한 · 표 구분선(긴 표를 행 경계로 자를 때)
MAX_SEARCH_BODY_CHARS = 2 * MAX_CHUNK_CHARS
MAX_SECTION_CONTEXT_CHARS = MAX_CHUNK_CHARS - 1
TABLE_RULE = re.compile(r"^\|(?:\s*:?-{3,}:?\s*\|)+\s*$")
# 청킹 방식(FILE_EMBEDDING_CHUNKING): element(기본, 기존 방식) | semantic | merge.
# 11/27 237쪽 RFP 평가(질문 50개, Recall@8·MRR): element 0.76·0.63, merge-1200 0.70·0.47,
# semantic 100-400 p50 0.76·0.60(청크 수는 element의 1/3). 큰 문서는 semantic 을 권장한다.
MERGE_CHUNK_CHARS = int(os.environ.get("FILE_EMBEDDING_MERGE_CHARS", "1200"))
# 원격 임베딩 한 번에 보낼 청크 수 · 동시 요청 수. 기본값은 기존과 같다(32개 · 순차).
# 개인 풀스택 실측(홈서버 BGE-M3): 64개 · 동시 2개가 처리량 최대(87개/초 → 140개/초), 128개는 422.
EMBED_BATCH_SIZE = int(os.environ.get("FILE_EMBEDDING_BATCH_SIZE", "64"))
EMBED_WORKERS = int(os.environ.get("FILE_EMBEDDING_WORKERS", "4"))
# 산출물 형식(FILE_EMBEDDING_ARTIFACT): v2(기본, JSON 하나) | v3(manifest + part 파일).
# v3은 청크 수와 관계없이 BE가 part 하나씩 일정한 메모리로 읽는다. BE가 v3 적재를 지원한 뒤에 켠다.
ARTIFACT_SCHEMA = "ptssam.embedding/v3"
LEGACY_SCHEMA = "ptssam.embedding/v2"
PART_CHUNKS = int(os.environ.get("FILE_EMBEDDING_PART_CHUNKS", "500"))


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


def chunking_mode() -> str:
    mode = os.environ.get("FILE_EMBEDDING_CHUNKING", "element").strip().lower()
    if mode not in {"semantic", "merge", "element"}:
        raise EmbeddingConfigurationError(f"Unknown FILE_EMBEDDING_CHUNKING: {mode}")
    return mode


def plan_chunks(doc: dict, file_id: str, embed=None) -> list[dict]:
    """슬라이드·엑셀은 기존 단위(슬라이드·행), 나머지 문서는 설정한 청킹 방식."""
    if doc["source"].get("format") in {"ppt", "pptx", "xlsx"}:
        return _document_chunks(doc, file_id)
    mode = chunking_mode()
    if mode == "semantic":
        from .semantic_chunks import semantic_chunks
        if embed is None:
            embed = embedding_provider().embed
        return semantic_chunks(doc, file_id, embed)
    return _document_chunks(doc, file_id, MERGE_CHUNK_CHARS if mode == "merge" else 0)


# ---------------------------------------------------------------- 표 · 그림 (조직 develop 그대로)
# 그림은 비전 분석(enrich → figures.py)의 제목·설명·읽은 값을, 긴 표는 반복 헤더를 검색 입력에만 붙인다.
# 인용 원문(chunk.text)에는 파서가 채택한 글자만 둔다.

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


def element_parts(element: dict) -> list[tuple[str, str]]:
    """요소 하나 → [(인용 원문, 검색 입력)]. 표·그림 처리는 조직 _element_parts 와 같다."""
    figure = element.get("figure") or {}
    return _element_parts(element.get("text") or "", element["type"], figure.get("analysis") or {})


def search_input(chunk: dict) -> str:
    """모델에 보낼 검색 입력: 섹션 경로(상한) + 요소별 검색 입력. 인용 원문과 다를 수 있다."""
    return "\n".join(filter(None, [" > ".join(chunk["sectionPath"])[:MAX_SECTION_CONTEXT_CHARS].rstrip(),
                                    *chunk.get("_search", [])]))


def _document_chunks(doc: dict, file_id: str, merge_chars: int = MERGE_CHUNK_CHARS) -> list[dict]:
    file_format = doc["source"].get("format")
    is_presentation = file_format in {"ppt", "pptx"}
    # 표·그림은 따로, 엑셀은 행(셀 범위) 단위로 둔다. 나머지 문단은 같은 섹션끼리 묶는다.
    merge_paragraphs = not is_presentation and file_format != "xlsx"
    chunks = []
    chunk = None
    search_length = 0
    current_group = None
    for element in doc["elements"]:
        kind = element["type"]
        figure = element.get("figure") or {}
        analysis = figure.get("analysis") or {}
        if kind in {"toc", "heading"} or analysis.get("rag_exclude"):
            continue
        element_id = element["id"]
        loc = element.get("loc") or {}
        sections = element.get("section_path") or []
        slide = loc.get("slide") if is_presentation else None
        if slide is not None:
            group, limit = ("slide", slide, tuple(sections)), MAX_CHUNK_CHARS
        elif merge_paragraphs and kind not in {"table", "figure"}:
            group, limit = ("section", tuple(sections)), merge_chars
        else:
            group, limit = ("element", element_id), MAX_CHUNK_CHARS
        for index, (quote, search) in enumerate(element_parts(element)):
            excerpt, search = quote.strip(), search.strip()
            if not excerpt:
                continue
            if (chunk is None or current_group != group
                    or len(chunk["text"]) + 1 + len(excerpt) > limit
                    or search_length + 1 + len(search) > MAX_SEARCH_BODY_CHARS):
                chunk = {"chunkId": f"{file_id}:{element_id}#{index}", "text": "", "sectionPath": sections,
                         "sourceRefs": [], "_search": []}
                chunks.append(chunk)
                current_group = group
                search_length = 0
            search_length += len(search) + bool(chunk["_search"])
            chunk["_search"].append(search)
            if chunk["text"]:
                chunk["text"] += "\n"
            start = len(chunk["text"])
            chunk["text"] += excerpt
            ref = {"elementId": element_id, "loc": loc, "textRange": {"start": start, "end": len(chunk["text"])}}
            if asset := figure.get("asset"):
                ref["asset"] = asset
            chunk["sourceRefs"].append(ref)
    return chunks


def embed_document(doc: dict, *, project_id: str, file_id: str) -> dict:
    from .semantic_chunks import embed_all

    provider = embedding_provider()
    chunks = plan_chunks(doc, file_id, provider.embed)
    if not chunks:
        raise ValueError("No searchable text in parsed document")
    search_texts = [search_input(chunk) for chunk in chunks]
    for chunk in chunks:
        chunk.pop("_search", None)
    vectors = embed_all(provider.embed, search_texts, batch=EMBED_BATCH_SIZE, workers=EMBED_WORKERS)
    for chunk, search_text, item in zip(chunks, search_texts, vectors, strict=True):
        # 해시는 모델에 보낸 검색 입력을 검증한다. 저장하는 text는 인용 원문이다.
        digest = hashlib.sha256(search_text.encode()).hexdigest()
        if item.content_sha256 != digest:
            raise ValueError("Embedding response does not match the requested text")
        chunk.update(contentSha256=digest, vector=list(item.vector))
    return {"schema": LEGACY_SCHEMA,
            "projectId": project_id, "fileId": file_id, "sourceSha256": doc["source"]["sha256"],
            "model": provider.model_id, "dimensions": provider.dimensions, "chunks": chunks}


def artifact_version() -> str:
    version = os.environ.get("FILE_EMBEDDING_ARTIFACT", "v2").strip().lower()
    if version not in {"v2", "v3"}:
        raise EmbeddingConfigurationError(f"Unknown FILE_EMBEDDING_ARTIFACT: {version}")
    return version


def legacy_artifact(result: dict) -> bytes:
    """v2: 청크와 벡터를 JSON 하나에 담는다(BE 적재 한도 64MiB)."""
    return json.dumps(result, ensure_ascii=False, allow_nan=False).encode()


def encode_vector(vector) -> str:
    """float32 little-endian → base64. 숫자 텍스트(값당 약 20자)보다 약 1/3 크기다."""
    return base64.b64encode(struct.pack(f"<{len(vector)}f", *vector)).decode("ascii")


def artifact_files(result: dict, manifest_key: str) -> tuple[list[tuple[str, bytes]], bytes]:
    """(part 파일 목록, manifest). part 키는 manifest 키 옆 디렉터리에 둔다."""
    base = manifest_key[:-len(".json")] if manifest_key.endswith(".json") else manifest_key
    chunks = result["chunks"]
    parts, refs = [], []
    for number, start in enumerate(range(0, len(chunks), PART_CHUNKS)):
        key = f"{base}/part-{number:04d}.json"
        body = [{**{k: v for k, v in chunk.items() if k != "vector"}, "vectorB64": encode_vector(chunk["vector"])}
                for chunk in chunks[start:start + PART_CHUNKS]]
        parts.append((key, json.dumps({"chunks": body}, ensure_ascii=False, allow_nan=False).encode()))
        refs.append({"key": key, "count": len(body)})
    manifest = {"schema": ARTIFACT_SCHEMA, **{k: result[k] for k in ("projectId", "fileId", "sourceSha256", "model", "dimensions")},
                "vectorEncoding": "f32le-base64", "chunkCount": len(chunks), "parts": refs}
    return parts, json.dumps(manifest, ensure_ascii=False).encode()
