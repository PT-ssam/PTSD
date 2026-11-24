"""파일 단위 임베딩. 추론 위치와 관계없이 동일한 근거와 1024차원 벡터를 반환한다."""
from __future__ import annotations

import hashlib
import os

from ..ai_eval.embeddings import BGEM3Provider, EmbeddingConfigurationError

MAX_CHUNK_CHARS = 2000
EMBED_BATCH_SIZE = 32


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


def _document_chunks(doc: dict, file_id: str) -> list[dict]:
    is_presentation = doc["source"].get("format") in {"ppt", "pptx"}
    chunks = []
    chunk = None
    current_group = None
    for element in doc["elements"]:
        kind = element["type"]
        figure = element.get("figure") or {}
        analysis = figure.get("analysis") or {}
        if kind in {"toc", "heading"} or analysis.get("rag_exclude"):
            continue
        # 인용 구간에는 파서가 추출한 텍스트만 넣는다.
        text = element.get("text") or ""
        element_id = element["id"]
        loc = element.get("loc") or {}
        sections = element.get("section_path") or []
        slide = loc.get("slide") if is_presentation else None
        group = ("slide", slide, tuple(sections)) if slide is not None else ("element", element_id)
        for offset in range(0, len(text), MAX_CHUNK_CHARS):
            excerpt = text[offset:offset + MAX_CHUNK_CHARS].strip()
            if not excerpt:
                continue
            if (chunk is None or current_group != group
                    or len(chunk["text"]) + 1 + len(excerpt) > MAX_CHUNK_CHARS):
                chunk = {
                    "chunkId": f"{file_id}:{element_id}#{offset // MAX_CHUNK_CHARS}",
                    "text": "",
                    "sectionPath": sections,
                    "sourceRefs": [],
                }
                chunks.append(chunk)
                current_group = group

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
            "\n".join(filter(None, [" > ".join(chunk["sectionPath"]), chunk["text"]]))
            for chunk in batch
        ]
        vectors = provider.embed(search_texts)
        for chunk, search_text, item in zip(batch, search_texts, vectors, strict=True):
            # 해시는 모델에 보낸 검색 입력을 검증한다. 저장하는 text는 인용 원문이다.
            digest = hashlib.sha256(search_text.encode()).hexdigest()
            if item.content_sha256 != digest:
                raise ValueError("Embedding response does not match the requested text")
            chunk.update(contentSha256=digest, vector=list(item.vector))
    return {"schema": "ptssam.embedding/v2",
            "projectId": project_id, "fileId": file_id, "sourceSha256": doc["source"]["sha256"],
            "model": provider.model_id, "dimensions": provider.dimensions, "chunks": chunks}
