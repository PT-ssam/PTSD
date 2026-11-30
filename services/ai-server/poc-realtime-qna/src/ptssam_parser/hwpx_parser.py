"""
HWPX 직접 파서 (추가 설치 없음): 압축 안의 XML에서 문단·표·그림·도형을 문서 순서대로 읽어 공통 JSON으로.

- 표: 실제 칸 구조(행·열 주소, 병합 rowSpan/colSpan, 머리행)를 그대로 읽음
- 그림: BinData의 원본 이미지를 저장하고, 어느 문단에 붙어 있는지(anchor) 기록
- 도형·글상자·차트(OLE): 이미지 파일이 없으므로 안의 글자만 읽고 needs_render 표시 (렌더링은 PDF 변환이 필요)
- 쪽 번호: HWPX에는 쪽 개념이 없지만, 한글이 저장해 둔 줄 배치 정보(lineseg의 vertpos)가 있으면
  세로 위치가 처음으로 돌아가는 지점을 새 쪽으로 보고 쪽 번호를 추정 (page_estimated=true)
"""
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from common import (AssetStore, ElementList, Meter, cells_to_markdown, file_sha256, grid_from_cells,
                    heading_level, is_caption, machine_info, stats_of, TOC_LINE, SENTENCE_END, caption_kind)

HWPUNIT_PER_PT = 100          # 1pt = 100 HWPUNIT (1/7200인치)
TINY_PT = 10
REPEAT_USES = 3
SHAPES = {"rect", "ellipse", "line", "arc", "polygon", "curve", "connectLine", "container"}


def L(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def child(el, name):
    for c in el:
        if L(c.tag) == name:
            return c
    return None


def children(el, name):
    return [c for c in el if L(c.tag) == name]


class HwpxReader:
    def __init__(self, path: Path, assets: AssetStore):
        self.path = path
        self.zf = zipfile.ZipFile(path)
        self.assets = assets
        self.E = ElementList()
        self.skipped = Counter()
        self.bin_href = {}
        self.styles = {}
        self.para_outline = {}
        self.bin_uses = Counter()
        self.page = 1
        self.last_vpos = -1
        self.pending_extra = 0
        self.body_h = None
        self.multi_column = False
        self.lineseg_seen = 0
        self._read_manifest()
        self._read_header()

    # ---------------------------------------------------------- 메타
    def _read_manifest(self):
        root = ET.fromstring(self.zf.read("Contents/content.hpf"))
        self.sections = []
        items = {}
        for el in root.iter():
            if L(el.tag) == "item":
                items[el.get("id")] = el.get("href")
                if (el.get("href") or "").startswith("BinData/"):
                    self.bin_href[el.get("id")] = el.get("href")
        for el in root.iter():
            if L(el.tag) == "itemref" and re.match(r"Contents/section\d+\.xml", items.get(el.get("idref"), "")):
                self.sections.append(items[el.get("idref")])
        if not self.sections:
            self.sections = sorted(n for n in self.zf.namelist() if re.match(r"Contents/section\d+\.xml", n))
        for n in self.zf.namelist():           # manifest에 없는 BinData도 파일명으로 찾을 수 있게
            if n.startswith("BinData/"):
                self.bin_href.setdefault(Path(n).stem, n)

    def _read_header(self):
        try:
            root = ET.fromstring(self.zf.read("Contents/header.xml"))
        except KeyError:
            return
        for el in root.iter():
            t = L(el.tag)
            if t == "style":
                self.styles[el.get("id")] = (el.get("name") or "", el.get("paraPrIDRef"))
            elif t == "paraPr":
                h = child(el, "heading")
                if h is not None and h.get("type") == "OUTLINE":
                    self.para_outline[el.get("id")] = int(h.get("level") or 0) + 1

    # ---------------------------------------------------------- 쪽 추정
    def _page_layout(self, sec_root):
        for el in sec_root.iter():
            if L(el.tag) == "pagePr":
                h = int(el.get("height") or 0)
                m = child(el, "margin")
                if m is not None:
                    h -= sum(int(m.get(k) or 0) for k in ("top", "bottom", "header", "footer"))
                if h > 0:
                    self.body_h = h
            elif L(el.tag) == "colPr" and int(el.get("colCount") or 1) > 1:
                self.multi_column = True

    def _track_page(self, p):
        if p.get("pageBreak") == "1" and self.last_vpos >= 0:
            self.page += 1
            self.last_vpos = -1
            self.pending_extra = 0
        arr = child(p, "linesegarray")
        segs = [s for s in arr if L(s.tag) == "lineseg"] if arr is not None else []
        if not segs:
            return
        self.lineseg_seen += 1
        first = int(segs[0].get("vertpos") or 0)
        if self.last_vpos >= 0 and first < self.last_vpos:
            self.page += max(1, self.pending_extra)
            self.pending_extra = 0
        elif self.pending_extra:
            self.page += self.pending_extra
            self.pending_extra = 0
        last = segs[-1]
        self.last_vpos = int(last.get("vertpos") or 0) + int(last.get("vertsize") or 0)
        # 문단 안의 큰 표·그림이 여러 쪽에 걸치면 넘어간 쪽 수를 미리 계산
        if self.body_h:
            tall = 0
            for run in children(p, "run"):
                for obj in run:
                    if L(obj.tag) in ("tbl", "pic") or L(obj.tag) in SHAPES:
                        sz = child(obj, "sz")
                        if sz is not None:
                            tall += int(sz.get("height") or 0)
            if tall:
                self.pending_extra = int((first + tall) / self.body_h)

    def loc(self, si, pi, extra=None):
        d = dict(locator=f"section:{si}:paragraph:{pi}", page=self.page if self.lineseg_seen else None,
                 page_estimated=True if self.lineseg_seen else None)
        if extra:
            d.update(extra)
        return d

    # ---------------------------------------------------------- 글
    def para_text(self, p):
        out = []
        for run in children(p, "run"):
            for c in run:
                t = L(c.tag)
                if t == "t":
                    for node in c.iter():
                        nt = L(node.tag)
                        if nt == "tab":
                            out.append("\t")
                        elif nt == "lineBreak":
                            out.append("\n")
                    out.append("".join(c.itertext()))
        return "".join(out).strip()

    def sublist_text(self, el):
        """셀·글상자·캡션 안 문단들의 글 (중첩 표는 칸 글자를 이어 붙임)."""
        parts = []
        for p in el.iter():
            if L(p.tag) == "p":
                t = self.para_text(p)
                if t:
                    parts.append(t)
        return "\n".join(parts)

    # ---------------------------------------------------------- 표
    def table(self, tbl, si, pi, anchor_style, in_table=None):
        rows = int(tbl.get("rowCnt") or 0)
        cols = int(tbl.get("colCnt") or 0)
        cells, header_rows, merged, inner_pics, nested = [], set(), False, [], []
        for tr in children(tbl, "tr"):
            for tc in children(tr, "tc"):
                addr = child(tc, "cellAddr")
                span = child(tc, "cellSpan")
                r = int(addr.get("rowAddr")) if addr is not None else 0
                c = int(addr.get("colAddr")) if addr is not None else 0
                rs = int(span.get("rowSpan") or 1) if span is not None else 1
                cs = int(span.get("colSpan") or 1) if span is not None else 1
                merged |= rs > 1 or cs > 1
                sub = child(tc, "subList")
                text = self.sublist_text(sub) if sub is not None else ""
                if tc.get("header") == "1":
                    header_rows.add(r)
                cells.append(dict(r=r, c=c, rs=rs, cs=cs, text=text))
                if sub is not None:
                    for obj in sub.iter():
                        if L(obj.tag) == "pic":
                            inner_pics.append(obj)
                    for p in children(sub, "p"):           # 칸 안에 들어 있는 표(중첩 표)
                        for run in children(p, "run"):
                            nested.extend(o for o in run if L(o.tag) == "tbl")
        rows = rows or (max((x["r"] + x["rs"] for x in cells), default=0))
        cols = cols or (max((x["c"] + x["cs"] for x in cells), default=0))
        # 제목 막대 표: 한국 공문서는 "Ⅰ | 사업 개요" 같은 장 제목을 1줄짜리 표로 그리는 경우가 많음 → 제목으로 바꿈
        filled = [x["text"].strip() for x in sorted(cells, key=lambda x: (x["r"], x["c"])) if x["text"].strip()]
        joined = " ".join(filled)
        if in_table is None and not nested and not inner_pics and 1 <= len(filled) <= 3 and len(joined) <= 40 \
                and rows * cols <= 12 and "\n" not in joined:
            first = filled[0]
            if re.fullmatch(r"[IVX]{1,4}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|제\s*\d+\s*[장편부]", first) and len(filled) > 1:
                return self.E.add_heading(1, f"{first}. {' '.join(filled[1:])}", self.loc(si, pi, dict(title_box=True)))
            if re.fullmatch(r"\d{1,2}", first) and len(filled) > 1:
                return self.E.add_heading(2, f"{first}. {' '.join(filled[1:])}", self.loc(si, pi, dict(title_box=True)))
            lv = heading_level(joined, True)
            if lv:
                return self.E.add_heading(lv, joined, self.loc(si, pi, dict(title_box=True)))
            if len(filled) == 1:
                return self.E.add("paragraph", joined, self.loc(si, pi, dict(title_box=True)))
        md = cells_to_markdown(grid_from_cells(cells, rows, cols))
        cap = child(tbl, "caption")
        caption = self.sublist_text(cap) if cap is not None else None
        sz = child(tbl, "sz")
        el = self.E.add("table", md, self.loc(si, pi), table=dict(
            rows=rows, cols=cols, cells=cells, markdown=md, method="hwpx.xml", has_merged=merged,
            needs_refine=False, header_rows=sorted(header_rows), caption=caption,
            height_pt=round(int(sz.get("height") or 0) / HWPUNIT_PER_PT, 1) if sz is not None else None,
            in_table=in_table))
        for pic in inner_pics:
            self.picture(pic, si, pi, in_table=el["id"])
        for nt in nested:
            # 중첩 표: 바깥 표의 칸 글자에도 들어 있지만, 구조를 살리려고 별도 표 요소로도 남김 (nested_in 표시)
            sub_el = self.table(nt, si, pi, anchor_style, in_table=el["id"])
            sub_el["table"]["nested_in"] = el["id"]
        return el

    # ---------------------------------------------------------- 그림·도형
    def picture(self, pic, si, pi, in_table=None, in_shape=None):
        img = None
        for e in pic.iter():
            if L(e.tag) == "img":
                img = e
                break
        sz = child(pic, "sz")
        if sz is None:
            sz = child(pic, "curSz")
        w = int(sz.get("width") or 0) / HWPUNIT_PER_PT if sz is not None else None
        h = int(sz.get("height") or 0) / HWPUNIT_PER_PT if sz is not None else None
        ref = img.get("binaryItemIDRef") if img is not None else None
        if w is not None and h is not None and min(w, h) < TINY_PT:
            self.skipped["tiny_images"] += 1
            return None
        if ref and self.bin_uses.get(ref, 0) >= REPEAT_USES:
            self.skipped["repeated_images"] += 1
            return None
        cap = child(pic, "caption")
        caption = self.sublist_text(cap) if cap is not None else None
        el = self.E.add("figure", caption or "", self.loc(si, pi), figure=dict(
            kind="raster", caption=caption, width_pt=round(w, 1) if w else None, height_pt=round(h, 1) if h else None,
            in_table=in_table, in_shape=in_shape, binary_ref=ref))
        href = self.bin_href.get(ref)
        if href:
            try:
                data = self.zf.read(href)
                a = self.assets.put(data, Path(href).suffix or ".png", el["id"])
                el["figure"]["asset"] = a["path"]
            except KeyError:
                el["figure"]["missing_binary"] = True
        return el

    def shape(self, obj, si, pi):
        """도형·글상자·묶음(container)·OLE: 안의 글자와 그림을 모으고, 이미지가 없으면 렌더링 필요로 표시."""
        texts, pics = [], []
        for e in obj.iter():
            t = L(e.tag)
            if t == "drawText":
                sub = child(e, "subList")
                if sub is not None:
                    txt = self.sublist_text(sub)
                    if txt:
                        texts.append(txt)
            elif t == "pic":
                pics.append(e)
        kind = "ole" if L(obj.tag) == "ole" else ("group" if L(obj.tag) == "container" else "drawing")
        sz = child(obj, "sz")
        w = int(sz.get("width") or 0) / HWPUNIT_PER_PT if sz is not None else None
        h = int(sz.get("height") or 0) / HWPUNIT_PER_PT if sz is not None else None
        if not texts and not pics and kind != "ole" and (w or 0) * (h or 0) < 40 * 40:
            self.skipped["small_shapes"] += 1        # 장식 선·작은 도형
            return
        if texts and not pics and kind == "drawing" and len(texts) == 1 and len(texts[0]) > 200:
            # 긴 글이 든 글상자 = 사실상 본문 → 문단으로
            self.E.add("paragraph", texts[0], self.loc(si, pi, dict(in_textbox=True)))
            return
        el = self.E.add("figure", " ".join(texts)[:2000], self.loc(si, pi), figure=dict(
            kind=kind, inner_text=" ".join(texts)[:2000], width_pt=round(w, 1) if w else None,
            height_pt=round(h, 1) if h else None, needs_render=True))
        for pic in pics:
            self.picture(pic, si, pi, in_shape=el["id"])

    # ---------------------------------------------------------- 문단
    def paragraph(self, p, si, pi):
        self._track_page(p)
        text = self.para_text(p)
        style_name, style_para = self.styles.get(p.get("styleIDRef"), ("", None))
        outline = self.para_outline.get(p.get("paraPrIDRef")) or self.para_outline.get(style_para)
        if not outline:
            m = re.match(r"^\s*개요\s*(\d)", style_name)
            outline = int(m.group(1)) if m else None
        if text:
            strong = bool(outline) or "제목" in style_name
            if TOC_LINE.search(text):
                self.E.add("toc", text, self.loc(si, pi))
            elif is_caption(text):
                self.E.add("caption", text, self.loc(si, pi))
            else:
                sentence = bool(SENTENCE_END.search(text)) and len(text) > 15
                level = outline if (outline and len(text) <= 60 and not sentence) else heading_level(text, strong)
                if level:
                    self.E.add_heading(min(level, 6), text, self.loc(si, pi), style=dict(style_name=style_name))
                else:
                    self.E.add("paragraph", text, self.loc(si, pi), style=dict(style_name=style_name))
        for run in children(p, "run"):
            for obj in run:
                t = L(obj.tag)
                if t == "tbl":
                    self.table(obj, si, pi, style_name)
                elif t == "pic":
                    self.picture(obj, si, pi)
                elif t in SHAPES or t == "ole":
                    self.shape(obj, si, pi)
                elif t == "equation":
                    script = child(obj, "script")
                    if script is not None and (script.text or "").strip():
                        self.E.add("paragraph", script.text.strip(), self.loc(si, pi, dict(equation=True)))
                elif t == "ctrl":
                    for c in obj:
                        ct = L(c.tag)
                        if ct in ("header", "footer"):
                            self.skipped["header_footer"] += 1
                        elif ct in ("footNote", "endNote"):
                            txt = self.sublist_text(c)
                            if txt:
                                self.E.add("note", txt, self.loc(si, pi, dict(note=ct)))

    def _count_bin_uses(self, roots):
        for root in roots:
            for e in root.iter():
                if L(e.tag) == "img" and e.get("binaryItemIDRef"):
                    self.bin_uses[e.get("binaryItemIDRef")] += 1
        # 반복 판단은 "3번 이상 쓰인 그림"이므로 처음 2번까지는 살리고 싶다면 기준을 바꿀 것
        self.bin_uses = Counter({k: (v if v >= REPEAT_USES else 0) for k, v in self.bin_uses.items()})

    def run(self):
        roots = [ET.fromstring(self.zf.read(name)) for name in self.sections]
        self._count_bin_uses(roots)
        for si, root in enumerate(roots):
            self._page_layout(root)
            if si > 0:
                self.page += 1          # 구역이 바뀌면 새 쪽에서 시작 (대부분의 공문서)
                self.last_vpos = -1
            for pi, p in enumerate(c for c in root if L(c.tag) == "p"):
                self.paragraph(p, si, pi)
        self.E.link_captions()
        self.E.link_anchors()
        return self.E

    def _link_captions(self):
        items = self.E.items
        for k, el in enumerate(items):
            if el["type"] not in ("table", "figure"):
                continue
            body = el[el["type"]]
            if body.get("caption"):
                continue
            for j in (k - 1, k + 1):
                if 0 <= j < len(items) and items[j]["type"] == "caption" and not items[j].get("caption_of") \
                        and caption_kind(items[j]["text"]) == el["type"]:
                    body["caption"] = items[j]["text"]
                    items[j]["caption_of"] = el["id"]
                    break


def parse_hwpx(path: Path, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    total = Meter().start()
    assets = AssetStore(out_dir)
    r = HwpxReader(path, assets)
    with Meter() as m_read:
        E = r.run()
    total.stop()
    els = E.items
    pages = r.page if r.lineseg_seen else None
    return dict(
        source=dict(file=path.name, sha256=file_sha256(path), format="hwpx", bytes=path.stat().st_size,
                    pages=None, pages_estimated=pages, page_estimate_note=(
                        "한글이 저장한 줄 배치 정보 기준 추정치. 여러 단 편집·쪽을 넘는 큰 표가 많으면 오차가 큼"
                        + (" (여러 단 편집 감지)" if r.multi_column else "")) if pages else
                    "줄 배치 정보가 없어 쪽 번호를 추정하지 못함 (PDF 변환 필요)",
                    sections_in_file=len(r.sections), parser="hwpx_parser(xml)", engine="direct"),
        sections=E.sections.sections,
        elements=els,
        assets=assets.list(),
        skipped=dict(r.skipped),
        pending=dict(figures_to_render=[e["id"] for e in els if e["type"] == "figure" and e["figure"].get("needs_render")],
                     figures_for_ai=[e["id"] for e in els if e["type"] == "figure" and e["figure"].get("asset")]),
        stats=stats_of(els),
        perf=dict(total=total.result(), read=m_read.result()),
        machine=machine_info(),
    )
