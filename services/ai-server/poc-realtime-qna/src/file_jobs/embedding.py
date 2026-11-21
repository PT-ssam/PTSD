"""파일 단위 임베딩. 추론 위치와 관계없이 동일한 근거와 1024차원 벡터를 반환한다."""
from __future__ import annotations

import hashlib
import os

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
            text = "\n".join(filter(None, [analysis.get("title"), analysis.get("description"), text]))
        sections = element.get("section_path") or []
        for start in range(0, len(text), 2000):
            excerpt = text[start:start + 2000].strip()
            if not excerpt:
                continue
            chunks.append({
                "chunkId": f"{file_id}:{element['id']}#{start // 2000}",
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
