"""PDF 표 영역 이미지 + 그 영역의 PDF 글자층 → 표 다시 읽기(file_jobs/tables.py)의 입력.

격리된 파서 프로세스(file_jobs/parser.py `_worker`) 안에서만 실행한다. 신뢰할 수 없는 PDF를 렌더링하는 일은
파서와 같은 격리·제한 시간 안에 두고, 밖의 워커는 만들어진 PNG와 글자만 읽는다.

출력: <doc 폴더>/table_crops/<표 id>.png, <doc 폴더>/table_crops/index.json
      index.json = {표 id: {"image": "table_crops/<id>.png", "pdf_text": 표 영역 글자(검증용)}}
table_crops/ 는 S3에 올리지 않는다(워커는 assets/ 만 올림).
"""
from __future__ import annotations

import json
from pathlib import Path

MARGIN_TOP = 24        # pt: 표 위 제목·캡션까지 이미지에 포함
MARGIN_BOTTOM = 30     # pt: 표 아래 캡션까지 검증용 글자층에 포함
MAX_PDF_TEXT = 20000


def render_table_crops(source: Path, doc_dir: Path, *, dpi: int = 200, max_tables: int = 300,
                       max_side: int = 2400) -> int:
    import fitz
    from pdf_parser import _lines

    doc = json.loads((doc_dir / "doc.json").read_text(encoding="utf-8"))
    tables = [e for e in doc["elements"]
              if e["type"] == "table" and (e.get("loc") or {}).get("bbox") and (e.get("loc") or {}).get("page")]
    tables = tables[:max_tables]
    if not tables:
        return 0
    out = doc_dir / "table_crops"
    out.mkdir(exist_ok=True)
    index = {}
    with fitz.open(source) as pdf:
        for t in tables:
            loc = t["loc"]
            if not 1 <= loc["page"] <= pdf.page_count:
                continue
            page = pdf[loc["page"] - 1]
            x0, y0, x1, y1 = loc["bbox"]
            rect = fitz.Rect(x0 - 4, y0 - MARGIN_TOP, x1 + 4, y1 + 4) & page.rect
            if rect.is_empty or rect.width < 10 or rect.height < 10:
                continue
            use_dpi = min(dpi, int(max_side * 72 / max(rect.width, rect.height)))
            png = page.get_pixmap(dpi=max(72, use_dpi), clip=rect).tobytes("png")
            name = f"{t['id']}.png"
            (out / name).write_bytes(png)
            vrect = fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y1 + MARGIN_BOTTOM) & page.rect
            lines, _ = _lines(page, tuple(vrect))
            index[t["id"]] = {"image": f"table_crops/{name}",
                              "pdf_text": "\n".join(ln["text"] for ln in lines)[:MAX_PDF_TEXT]}
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    return len(index)
