"""
HWP(5.0 바이너리) 직접 읽기 → 공통 doc.json

  - 읽기: hwp-hwpx-parser (Apache 2.0, 순수 Python) — 한글·LibreOffice·Java 없이 HWP 안의 레코드에서 글·표·그림을 꺼냄
  - 이 파일: 그 결과를 문단·제목·표·그림 요소로 나눠 공통 구조로 맞춤
      제목   번호 모양(Ⅰ. / 1. / 가. …)으로 판별 (PDF와 같은 규칙), 장 제목 막대 표 → 제목
      표     행·열 그대로 (이 라이브러리는 칸 병합 정보를 주지 않아 has_merged=False)
      그림   라이브러리의 [IMAGE] 표시는 HWP에서 위치가 어긋나는 경우가 있어 쓰지 않고,
             HWP 레코드를 직접 훑어 "그림 바로 앞 문단"을 찾아 그 뒤에 배치. 그 문단이 표 칸 안이면 in_table
             작은 이미지(20px 미만)·3번 이상 쓰인 이미지(로고 등)는 제외
  - 쪽 번호·좌표는 없음 (문단 순서와 앞뒤 문단으로 위치 표시)

  pip install hwp-hwpx-parser olefile pillow
"""
import io
import re
import struct
from collections import Counter
from pathlib import Path

from common import (ITEM_START, PAGE_NUM, TOC_LINE, AssetStore, ElementList, Meter, cells_to_markdown,
                    file_sha256, heading_level, is_caption, machine_info, stats_of)

BULLET = re.compile(r"^\s*([□■○●◦◎▪▫◆◇▶▷►·•※*\-–➀-➉①-⑳]|o\s|ㅇ\s)")   # pdf_parser와 같은 규칙
TINY_PX = 20          # 이보다 작은 이미지(px)는 장식으로 보고 제외
REPEAT_USES = 3       # 문서에 3번 이상 쓰인 같은 이미지 = 로고 등
IMG_MARK = re.compile(r"\[IMAGE(?::\s*[^\]]+)?\]")
TAB_JUNK = re.compile(r"\s?[㐀-鿿豈-﫿][Ā-˿]\s?")   # 목차 점선 탭이 "躷ȃ"로 깨지는 현상
TAG_PARA_TEXT, TAG_TABLE, TAG_PICTURE = 0x10 + 51, 0x10 + 61, 0x10 + 69
KEEP = re.compile(r"[0-9A-Za-z가-힣]")


def _n(text):
    return "".join(KEEP.findall(text or ""))


def _split_row(line):
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", body)]


def _is_sep(line):
    return bool(re.fullmatch(r"\|?(\s*:?-{3,}:?\s*\|)+\s*", line.strip()))


class HwpReader:
    def __init__(self, path: Path, assets: AssetStore):
        import hwp_hwpx_parser as hp
        from hwp_hwpx_parser import ExtractOptions, ImageMarkerStyle, TableStyle
        self.path = path
        self.assets = assets
        self.E = ElementList()
        self.skipped = Counter()
        self.reader = hp.Reader(str(path))
        enc = getattr(self.reader, "is_encrypted", False)
        if enc() if callable(enc) else enc:
            raise RuntimeError("암호가 걸린 HWP 파일은 읽을 수 없습니다.")
        self.h5 = hp.HWP5Reader(str(path))
        self.opts = ExtractOptions(table_style=TableStyle.MARKDOWN, image_marker=ImageMarkerStyle.NONE,
                                   paragraph_separator="\n", line_separator="\n")
        self.images = {im.filename: im for im in self.reader.get_images()}

    # ---------------------------------------------------------- 1. 글 흐름 → 블록
    def blocks(self):
        lines = self.reader.extract_text(self.opts).split("\n")
        out, i = [], 0
        while i < len(lines):
            if lines[i].lstrip().startswith("|"):
                j = i
                while j < len(lines) and lines[j].lstrip().startswith("|"):
                    j += 1
                b = self._table_block(lines[i:j], i)
                if b:
                    out.append(b)
                i = j
                continue
            b = self._text_block(lines[i], i)
            if b:
                out.append(b)
            i += 1
        return out

    def _text_block(self, line, i):
        text = re.sub(r"\s{2,}", " ", IMG_MARK.sub("", TAB_JUNK.sub(" … ", line))).strip()
        if not text or PAGE_NUM.match(text):
            return None
        loc = dict(locator=f"line:{i}")
        if TOC_LINE.search(text):
            return dict(kind="toc", text=text, loc=loc)
        if is_caption(text):
            return dict(kind="caption", text=text, loc=loc)
        lv = heading_level(text)
        if lv:
            return dict(kind="heading", level=lv, text=text, loc=loc)
        return dict(kind="list_item" if (ITEM_START.match(text) or BULLET.match(text)) else "paragraph",
                    text=text, loc=loc)

    def _table_block(self, lines, i):
        rows = [_split_row(ln) for ln in lines if not _is_sep(ln)]
        rows = [[IMG_MARK.sub("", TAB_JUNK.sub(" ", c)).strip() for c in r] for r in rows]
        rows = [r for r in rows if any(r)]
        if not rows:
            return None
        ncols = max(len(r) for r in rows)
        rows = [r + [""] * (ncols - len(r)) for r in rows]
        filled = [c for r in rows for c in r if c]
        joined = " ".join(filled)
        loc = dict(locator=f"line:{i}")
        if 1 <= len(filled) <= 3 and len(joined) <= 40 and len(rows) * ncols <= 12:    # 제목 막대 표
            first = filled[0]
            if re.fullmatch(r"[IVX]{1,4}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|제\s*\d+\s*[장편부]", first) and len(filled) > 1:
                return dict(kind="heading", level=1, text=f"{first}. {' '.join(filled[1:])}", loc=dict(loc, title_box=True))
            if re.fullmatch(r"\d{1,2}", first) and len(filled) > 1:
                return dict(kind="heading", level=2, text=f"{first}. {' '.join(filled[1:])}", loc=dict(loc, title_box=True))
            lv = heading_level(joined, True)
            if lv:
                return dict(kind="heading", level=lv, text=joined, loc=dict(loc, title_box=True))
            if len(filled) == 1:
                return dict(kind="paragraph", text=joined, loc=dict(loc, title_box=True))
        return dict(kind="table", rows=rows, ncols=ncols, loc=loc, text=" ".join(filled))

    # ---------------------------------------------------------- 2. 그림 위치 (레코드 직접)
    def pictures(self):
        """[(이미지 이름, 바로 앞 문단 글자, 그 뒤 첫 문단 글자, 표 안 여부)] 문서 순서대로."""
        h5 = self.h5
        out = []
        for si in h5._iter_sections():
            recs = list(h5._parse_records(h5._read_section(si)))
            last_text, table_levels = "", []
            for k, (tag, level, data) in enumerate(recs):
                while table_levels and level <= table_levels[-1]:
                    table_levels.pop()
                if tag == TAG_TABLE:
                    table_levels.append(level)
                elif tag == TAG_PARA_TEXT:
                    t = h5._decode_paragraph_plain(data).strip()
                    if _n(t):
                        last_text = t
                elif tag == TAG_PICTURE and len(data) >= 73:
                    bid = struct.unpack_from("<H", data, 71)[0]
                    name = h5._get_image_name_by_bindata_id(bid) if bid else None
                    if not name:
                        continue
                    after = ""
                    for tag2, _, d2 in recs[k + 1:k + 40]:
                        if tag2 == TAG_PARA_TEXT:
                            t2 = h5._decode_paragraph_plain(d2).strip()
                            if _n(t2):
                                after = t2
                                break
                    out.append(dict(name=name, before=last_text, after=after, in_table=bool(table_levels)))
        return out

    def place(self, blocks, pics):
        """그림을 '바로 앞 문단'이 들어 있는 블록 뒤에 끼워 넣음 (앞에서부터 순서를 지키며 찾음)."""
        norms = [_n(b.get("text", "")) for b in blocks]
        uses = Counter(p["name"] for p in pics)
        by_pos, cur = {}, -1
        for p in pics:
            if uses[p["name"]] >= REPEAT_USES:
                self.skipped["repeated_images"] += 1
                continue
            key = _n(p["before"])[:40]
            pos = None
            if key:
                for rng in (range(max(cur, 0), len(blocks)), range(0, len(blocks))):
                    pos = next((i for i in rng if key in norms[i]), None)
                    if pos is not None:
                        break
            if pos is None:
                ak = _n(p["after"])[:40]
                nxt = next((i for i in range(max(cur, 0), len(blocks)) if ak in norms[i]), None) if ak else None
                pos = (nxt - 1) if nxt is not None else cur
            host = blocks[pos] if p["in_table"] and 0 <= pos < len(blocks) and blocks[pos]["kind"] == "table" else None
            by_pos.setdefault(pos, []).append(dict(kind="figure", name=p["name"], host=id(host) if host else None))
            cur = max(cur, pos)
        out = list(by_pos.get(-1, []))
        for i, b in enumerate(blocks):
            out.append(b)
            out += by_pos.get(i, [])
        return out

    # ---------------------------------------------------------- 3. 요소로
    def _image_asset(self, name, el_id):
        im = self.images.get(name)
        if im is None:
            return None
        data, ext = im.data, (im.format or "png").lower()
        w = h = None
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as pic:
                w, h = pic.size
                if ext not in ("png", "jpg", "jpeg", "gif"):
                    buf = io.BytesIO()
                    (pic if pic.mode in ("RGB", "RGBA", "L") else pic.convert("RGBA")).save(buf, "PNG")
                    data, ext = buf.getvalue(), "png"
        except Exception:
            pass
        if w is not None and min(w, h) < TINY_PX:
            return "tiny"
        return self.assets.put(data, ext, el_id, w, h)

    def run(self):
        blocks = self.place(self.blocks(), self.pictures())
        table_ids = {}
        for b in blocks:
            k = b["kind"]
            if k == "heading":
                self.E.add_heading(b["level"], b["text"], b["loc"])
            elif k == "table":
                rows = b["rows"]
                cells = [dict(r=i, c=j, rs=1, cs=1, text=c) for i, r in enumerate(rows) for j, c in enumerate(r)]
                md = cells_to_markdown(rows)
                el = self.E.add("table", md, b["loc"], table=dict(
                    rows=len(rows), cols=b["ncols"], cells=cells, markdown=md, method="hwp_hwpx_parser",
                    has_merged=False, needs_refine=False, caption=None))
                table_ids[id(b)] = el["id"]
            elif k == "figure":
                host = table_ids.get(b["host"]) if b["host"] else None
                el = self.E.add("figure", "", {}, figure=dict(kind="raster", asset=None, caption=None, inner_text="",
                                                             in_table=host, source_name=b["name"]))
                a = self._image_asset(b["name"], el["id"])
                if a in (None, "tiny"):
                    self.E.items.pop()
                    self.skipped["tiny_images" if a == "tiny" else "image_not_found"] += 1
                    continue
                el["figure"].update(asset=a["path"], width_px=a["width_px"], height_px=a["height_px"])
            else:
                self.E.add(k, b["text"], b["loc"])
        self.E.link_captions()
        self.E.link_anchors()
        self.reader.close()
        try:
            self.h5.close()
        except Exception:
            pass
        return self.E


def parse_hwp(path: Path, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    total = Meter().start()
    assets = AssetStore(out_dir)
    r = HwpReader(path, assets)
    with Meter() as m_read:
        E = r.run()
    total.stop()
    els = E.items
    return dict(
        source=dict(file=path.name, sha256=file_sha256(path), format="hwp", bytes=path.stat().st_size,
                    pages=None, pages_estimated=None,
                    page_estimate_note="HWP 직접 읽기: 쪽 번호·좌표 없음 (문단 순서로 위치 표시)",
                    parser="hwp_parser(hwp-hwpx-parser)", engine="direct"),
        sections=E.sections.sections,
        elements=els,
        assets=assets.list(),
        skipped=dict(r.skipped),
        pending=dict(figures_for_ai=[e["id"] for e in els if e["type"] == "figure" and e["figure"].get("asset")]),
        stats=stats_of(els),
        perf=dict(total=total.result(), read=m_read.result()),
        machine=machine_info(),
    )
