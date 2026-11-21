"""
DOCX·PPTX (+실험: PDF 전체 Docling) → Docling 문서 모델 → 공통 JSON

DOCX·PPTX는 구조가 파일에 들어 있어 Docling의 단순 파이프라인(레이아웃·표 AI 모델 없음)으로 처리됩니다.
PPTX는 슬라이드 번호를 쪽 번호로 씁니다.
PDF를 --engine docling 으로 넣으면 레이아웃·표 구조 모델을 쓰는 전체 Docling 처리가 됩니다(모델 다운로드 필요).
"""
from pathlib import Path

from common import (AssetStore, ElementList, Meter, cells_to_markdown, file_sha256, grid_from_cells,
                    heading_level, is_caption, machine_info, stats_of)


def _loc(item, doc, kind):
    loc = dict(locator=getattr(item, "self_ref", None))
    prov = getattr(item, "prov", None) or []
    if prov:
        p = prov[0]
        loc["page"] = p.page_no
        if kind == "pdf" and p.bbox is not None:
            try:
                h = doc.pages[p.page_no].size.height
                bb = p.bbox.to_top_left_origin(page_height=h)
                loc["bbox"] = [round(bb.l, 1), round(bb.t, 1), round(bb.r, 1), round(bb.b, 1)]
            except Exception:
                pass
        if kind == "pptx":
            loc["slide"] = p.page_no
    return loc


def _inside_table_or_picture(item, ddoc):
    ref = getattr(item, "parent", None)
    for _ in range(20):
        cref = str(getattr(ref, "cref", "") or "")
        if not cref or cref == "#/body":
            return False
        if cref.startswith(("#/tables/", "#/pictures/")):
            return True
        try:
            ref = ref.resolve(ddoc).parent
        except Exception:
            return False
    return False


def parse_with_docling(path: Path, out_dir: Path, kind: str):
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.base_models import InputFormat
    from docling_core.types.doc import DocItemLabel, PictureItem, TableItem, TextItem

    out_dir.mkdir(parents=True, exist_ok=True)
    total = Meter().start()
    with Meter() as m_conv:
        if kind == "pdf":
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            po = PdfPipelineOptions()
            po.do_ocr = False
            po.do_table_structure = True
            po.generate_picture_images = True
            po.images_scale = 2.0
            conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=po)})
        else:
            conv = DocumentConverter()
        res = conv.convert(str(path))
        ddoc = res.document

    m_map = Meter().start()
    E = ElementList()
    assets = AssetStore(out_dir)
    skipped = {}
    for item, _level in ddoc.iterate_items():
        label = getattr(item, "label", None)
        if _inside_table_or_picture(item, ddoc):
            continue          # 표 칸·그림 안의 글은 표·그림 요소에 이미 들어 있음
        loc = _loc(item, ddoc, kind)
        if isinstance(item, TableItem):
            data = item.data
            cells = []
            for c in data.table_cells:
                cells.append(dict(r=c.start_row_offset_idx, c=c.start_col_offset_idx,
                                  rs=max(1, c.end_row_offset_idx - c.start_row_offset_idx),
                                  cs=max(1, c.end_col_offset_idx - c.start_col_offset_idx), text=c.text or ""))
            md = cells_to_markdown(grid_from_cells(cells, data.num_rows, data.num_cols))
            try:
                cap = item.caption_text(ddoc) or None
            except Exception:
                cap = None
            E.add("table", md, loc, table=dict(rows=data.num_rows, cols=data.num_cols, cells=cells, markdown=md,
                                               method=f"docling.{kind}", caption=cap,
                                               has_merged=any(c["rs"] > 1 or c["cs"] > 1 for c in cells),
                                               needs_refine=False,
                                               header_rows=sorted({c.start_row_offset_idx for c in data.table_cells
                                                                   if getattr(c, "column_header", False)})))
        elif isinstance(item, PictureItem):
            try:
                cap = item.caption_text(ddoc) or None
            except Exception:
                cap = None
            el = E.add("figure", cap or "", loc, figure=dict(kind="raster", caption=cap))
            img = None
            try:
                img = item.get_image(ddoc)
            except Exception:
                pass
            if img is not None:
                import io
                b = io.BytesIO()
                img.save(b, "PNG")
                a = assets.put(b.getvalue(), "png", el["id"], *img.size)
                el["figure"]["asset"] = a["path"]
                el["figure"]["width_px"], el["figure"]["height_px"] = img.size
            else:
                el["figure"]["needs_render"] = True
        elif isinstance(item, TextItem):
            text = (item.text or "").strip()
            if not text:
                continue
            if label in (DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER):
                skipped["header_footer"] = skipped.get("header_footer", 0) + 1
                continue
            if label == DocItemLabel.TITLE:
                E.add_heading(1, text, loc)
            elif label == DocItemLabel.SECTION_HEADER:
                lv = getattr(item, "level", 1) or 1
                E.add_heading(min(6, lv + 1), text, loc)
            elif label == DocItemLabel.CAPTION or is_caption(text):
                E.add("caption", text, loc)
            elif label == DocItemLabel.LIST_ITEM:
                E.add("list_item", text, loc)
            elif label in (DocItemLabel.FOOTNOTE,):
                E.add("note", text, loc)
            else:
                lv = heading_level(text, False)
                if lv:
                    E.add_heading(lv, text, loc)
                else:
                    E.add("paragraph", text, loc)
    E.link_captions()
    E.link_anchors()
    m_map.stop()
    total.stop()
    els = E.items
    n_pages = len(ddoc.pages) if getattr(ddoc, "pages", None) else None
    return dict(
        source=dict(file=path.name, sha256=file_sha256(path), format=kind, bytes=path.stat().st_size,
                    pages=n_pages if kind in ("pdf", "pptx") else None, parser="docling", engine=f"docling.{kind}",
                    status=str(getattr(res, "status", ""))),
        sections=E.sections.sections,
        elements=els,
        assets=assets.list(),
        skipped=skipped,
        pending=dict(figures_to_render=[e["id"] for e in els if e["type"] == "figure" and e["figure"].get("needs_render")],
                     figures_for_ai=[e["id"] for e in els if e["type"] == "figure" and e["figure"].get("asset")]),
        stats=stats_of(els),
        perf=dict(total=total.result(), convert=m_conv.result(), map=m_map.result()),
        machine=machine_info(),
    )
