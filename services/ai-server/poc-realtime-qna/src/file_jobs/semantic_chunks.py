"""시맨틱 청킹: 같은 섹션 안에서 이웃 문단의 임베딩 유사도가 떨어지는 곳에서 자른다.

- 단위: 파서가 만든 문단·목록 요소. 2,000자를 넘는 요소는 2,000자씩 나눈다.
- 경계: 섹션이 바뀌면 항상 자른다. 섹션 안에서는
  (1) 청크가 max_chars 를 넘게 되면 자르고,
  (2) 청크가 min_chars 이상이고 다음 문단과의 코사인 유사도가 문서 전체 이웃 유사도의
      하위 percentile 보다 낮으면 자른다(주제가 바뀌는 곳).
- 표·그림은 따로 둔다. 슬라이드·엑셀은 기존 방식(embedding._document_chunks)을 쓴다.
- 인용: 청크 안에서도 문단마다 sourceRefs(쪽·좌표·문자 구간)를 남긴다.
"""
from __future__ import annotations

import math
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Sequence

MAX_ELEMENT_CHARS = 2000
MAX_SEARCH_BODY_CHARS = 2 * MAX_ELEMENT_CHARS


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, "").strip() or default)


def semantic_settings() -> dict:
    return {
        "min_chars": _env_int("FILE_EMBEDDING_SEMANTIC_MIN_CHARS", 100),
        "max_chars": _env_int("FILE_EMBEDDING_SEMANTIC_MAX_CHARS", 400),
        "percentile": _env_int("FILE_EMBEDDING_SEMANTIC_PERCENTILE", 50),
    }


def embed_all(embed: Callable[[list[str]], list], texts: Sequence[str], *, batch: int = 64, workers: int = 2) -> list:
    """64개씩 나눠 최대 2개를 동시에 보낸다(홈서버 실측: 순차 초당 87개 → 동시 2개 초당 140개)."""
    batches = [list(texts[i:i + batch]) for i in range(0, len(texts), batch)]
    if len(batches) <= 1 or workers <= 1:
        return [item for part in batches for item in embed(part)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [item for part in pool.map(embed, batches) for item in part]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _percentile(values: list[float], pct: int) -> float:
    if not values:
        return -1.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct / 100
    lo, hi = math.floor(k), math.ceil(k)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def _units(doc: dict) -> list[dict]:
    """인용 가능한 최소 단위. 표·그림은 standalone=True. 긴 표는 행 경계로, 그림은 비전 분석 값을 검색 입력에
    붙여 나눈다(embedding.element_parts, 조직 develop 과 같은 규칙)."""
    from .embedding import element_parts
    units = []
    for element in doc["elements"]:
        kind = element["type"]
        figure = element.get("figure") or {}
        analysis = figure.get("analysis") or {}
        if kind in {"toc", "heading"} or analysis.get("rag_exclude"):
            continue
        for piece, (quote, search) in enumerate(element_parts(element)):
            excerpt = quote.strip()
            if not excerpt:
                continue
            units.append({
                "element_id": element["id"], "piece": piece, "text": excerpt, "search": search.strip(),
                "loc": element.get("loc") or {}, "sections": element.get("section_path") or [],
                "asset": figure.get("asset"), "standalone": kind in {"table", "figure"},
            })
    return units


def semantic_chunks(doc: dict, file_id: str, embed: Callable[[list[str]], list], *,
                    min_chars: int | None = None, max_chars: int | None = None,
                    percentile: int | None = None) -> list[dict]:
    settings = semantic_settings()
    min_chars = settings["min_chars"] if min_chars is None else min_chars
    max_chars = settings["max_chars"] if max_chars is None else max_chars
    percentile = settings["percentile"] if percentile is None else percentile

    units = _units(doc)
    flowing = [i for i, unit in enumerate(units) if not unit["standalone"]]
    vectors = {}
    if flowing:
        embedded = embed_all(embed, [units[i]["text"] for i in flowing])
        vectors = {i: item.vector for i, item in zip(flowing, embedded, strict=True)}

    # 같은 섹션에서 이웃한 문단끼리의 유사도. 문서 전체 분포로 "주제가 바뀌는" 기준을 잡는다.
    similarity = {}
    for prev, cur in zip(flowing, flowing[1:]):
        if cur == prev + 1 and units[prev]["sections"] == units[cur]["sections"]:
            similarity[cur] = _cosine(vectors[prev], vectors[cur])
    threshold = _percentile(list(similarity.values()), percentile)

    chunks: list[dict] = []
    chunk = None
    for index, unit in enumerate(units):
        new_chunk = (
            chunk is None or unit["standalone"] or chunk["_standalone"]
            or chunk["sectionPath"] != unit["sections"]
            or len(chunk["text"]) + 1 + len(unit["text"]) > max_chars
            or sum(len(x) + 1 for x in chunk["_search"]) + len(unit["search"]) > MAX_SEARCH_BODY_CHARS
            or (len(chunk["text"]) >= min_chars and similarity.get(index, 1.0) < threshold)
        )
        if new_chunk:
            chunk = {"chunkId": f"{file_id}:{unit['element_id']}#{unit['piece']}", "text": "",
                     "sectionPath": unit["sections"], "sourceRefs": [], "_search": [],
                     "_standalone": unit["standalone"]}
            chunks.append(chunk)
        if chunk["text"]:
            chunk["text"] += "\n"
        start = len(chunk["text"])
        chunk["text"] += unit["text"]
        ref = {"elementId": unit["element_id"], "loc": unit["loc"],
               "textRange": {"start": start, "end": len(chunk["text"])}}
        if unit["asset"]:
            ref["asset"] = unit["asset"]
        chunk["sourceRefs"].append(ref)
        chunk["_search"].append(unit["search"])
    for chunk in chunks:
        chunk.pop("_standalone")
    return chunks
