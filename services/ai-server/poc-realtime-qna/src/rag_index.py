"""원본 PDF에서 페이지 번호를 보존하며 chunk를 추출 -> 임베딩 -> FAISS 인덱스로 구성한다.

`proposal.md`가 아니라 원본 PDF를 직접 파싱하는 이유: 보고서에서 "제안서 §섹션 p.29"
형태로 근거를 인용해야 하는데(UI 시안 06 보고서 화면 확인 사항), proposal.md로 정리하는
과정에서 페이지 경계 정보가 사라지기 때문이다. 인덱스는 메모리에만 두고 매 실행마다
새로 빌드한다.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

import faiss
import numpy as np
import pdfplumber
from openai import OpenAI

from .config import Config

_SECTION_RE = re.compile(r"^(\d+\.\s+\S.*|□\s+\S.*)$")
_PAGE_FOOTER_RE = re.compile(r"^-\s*\d+\s*-$")


@dataclass
class Chunk:
    id: int
    text: str
    section: str
    page: int

    @property
    def citation(self) -> str:
        """LLM에게 만들라고 시키지 않고 코드가 직접 계산하는 인용 — 페이지 번호를
        모델이 지어내는 걸 원천 차단하기 위함."""
        return f"제안서 {self.section} p.{self.page}"


def _undouble(s: str) -> str:
    """PDF 표지 제목처럼 글자가 두 번씩 겹쳐 추출되는 레이아웃 버그를 보정한다."""
    out: list[str] = []
    i = 0
    while i < len(s):
        if i + 1 < len(s) and s[i] == s[i + 1] and not s[i].isspace():
            out.append(s[i])
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _extract_paragraphs(pdf_path: str) -> list[tuple[int, str]]:
    paragraphs: list[tuple[int, str]] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            if page.page_number == 1:
                text = _undouble(text)
            lines = [ln for ln in text.split("\n") if not _PAGE_FOOTER_RE.match(ln.strip())]
            text = "\n".join(lines)
            for para in re.split(r"\n\s*\n", text):
                para = para.strip()
                if para:
                    paragraphs.append((page.page_number, para))
    return paragraphs


def chunks_from_pdf(pdf_path: str, size: int, overlap: int) -> list[Chunk]:
    """단락 경계를 존중하면서 size자 내외로 슬라이딩 윈도우 청크를 만들고, 각 청크가
    시작한 페이지 번호와 가장 가까운 상위 섹션 제목을 같이 기록한다."""
    paragraphs = _extract_paragraphs(pdf_path)

    chunks: list[Chunk] = []
    buf = ""
    buf_start_page: int | None = None
    current_section = "(머리말)"

    def flush():
        nonlocal buf, buf_start_page
        if buf.strip():
            chunks.append(
                Chunk(id=len(chunks), text=buf.strip(), section=current_section, page=buf_start_page or 1)
            )
        buf = ""
        buf_start_page = None

    for page_num, para in paragraphs:
        first_line = para.splitlines()[0]
        if _SECTION_RE.match(first_line):
            current_section = first_line.strip()
        if len(buf) + len(para) + 2 > size and buf:
            flush()
            tail = chunks[-1].text[-overlap:] if chunks else ""
            buf = tail
        if buf_start_page is None:
            buf_start_page = page_num
        buf += ("\n\n" if buf else "") + para

    flush()
    return chunks


@dataclass
class RagIndex:
    chunks: list[Chunk]
    index: "faiss.Index"
    embed_model: str
    build_seconds: float


def build_index(config: Config, chunks: list[Chunk]) -> RagIndex:
    if not chunks:
        raise RuntimeError("청크를 하나도 만들지 못했습니다 (PDF 추출 결과가 비어있음).")

    t0 = time.perf_counter()
    client = OpenAI(api_key=config.openai_api_key)
    resp = client.embeddings.create(model=config.rag_embed_model, input=[c.text for c in chunks])
    vecs = np.array([d.embedding for d in resp.data], dtype="float32")
    faiss.normalize_L2(vecs)

    index = faiss.IndexFlatIP(vecs.shape[1])
    index.add(vecs)

    build_seconds = time.perf_counter() - t0
    return RagIndex(chunks=chunks, index=index, embed_model=config.rag_embed_model, build_seconds=build_seconds)


def retrieve(client: OpenAI, rag: RagIndex, query: str, top_k: int) -> tuple[list[Chunk], float]:
    t0 = time.perf_counter()
    resp = client.embeddings.create(model=rag.embed_model, input=[query])
    qvec = np.array([resp.data[0].embedding], dtype="float32")
    faiss.normalize_L2(qvec)
    scores, idxs = rag.index.search(qvec, top_k)
    elapsed = time.perf_counter() - t0
    hits = [rag.chunks[i] for i in idxs[0] if i != -1]
    return hits, elapsed
