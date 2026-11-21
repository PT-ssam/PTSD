"""
공통 부분: 결과 JSON 구조, 섹션(제목 계층) 추적, 캡션 판단, 이미지 자산 저장, 성능 측정.

모든 형식(PDF, HWPX, DOCX, PPTX)의 결과는 아래 구조 하나로 맞춥니다.

doc.json
{
  "schema": "ptssam.parse/v1",
  "source":  { file, sha256, format, bytes, pages, logical_pages, page_mode, parser, engine, parsed_at },
  "sections": [ { id, level, title, path, element_id } ],          # 제목 계층 (목차)
  "elements": [                                                     # 읽는 순서대로
    { id, order, type,              # heading | paragraph | list_item | caption | toc | table | figure | ocr_text | note
      text,                         # 글 (표는 markdown, 그림은 캡션+그림 안 글자)
      section_path: [..],           # 이 요소가 속한 제목 경로
      loc: { page, logical_page, bbox, locator, page_estimated },
      table:  { rows, cols, cells:[{r,c,rs,cs,text}], markdown, method, has_merged, needs_refine,
                caption, group, continued_from },
      figure: { kind, asset, caption, inner_text, width_pt, height_pt, needs_render, anchor_before, anchor_after,
                in_table },
      style:  { font_size, bold, style_name } }
  ],
  "assets":  [ { id, path, sha1, width_px, height_px, bytes, used_by: [element ids] } ],
  "skipped": { decoration_images, tiny_images, repeated_images, header_footer, duplicate_text_spans, ... },
  "pending": { ocr_pages: [..], tables_to_refine: [..], figures_to_render: [..] },   # 이후 단계에서 할 일
  "stats":   { 요소 종류별 개수 등 },
  "perf":    { 단계별 경과·CPU·최대 메모리 },
  "machine": { 장비 정보 }
}

loc.bbox는 PDF 좌표(pt, 왼쪽 위 원점). 흐름형 문서(HWPX/DOCX)는 bbox 대신 locator(섹션·문단 번호)를 씁니다.
"""
import hashlib
import json
import os
import platform
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "ptssam.parse/v1"

try:
    import psutil
except ImportError:
    psutil = None


def log(msg=""):
    print(msg, flush=True)


# ---------------------------------------------------------------- 성능 측정
class Meter:
    """경과 시간(wall)·CPU 시간(user+sys)·최대 메모리(psutil 샘플링)를 함께 잼."""

    def __init__(self, sample_children=False):
        self.proc = psutil.Process() if psutil else None
        self.children = sample_children
        self.peak = 0
        self._stop = threading.Event()
        self._t = None

    def _rss(self):
        rss = self.proc.memory_info().rss
        if self.children:
            for c in self.proc.children(recursive=True):
                try:
                    rss += c.memory_info().rss
                except Exception:
                    pass
        return rss

    def _sample(self):
        while not self._stop.is_set():
            try:
                self.peak = max(self.peak, self._rss())
            except Exception:
                pass
            time.sleep(0.05)

    def _child_cpu(self):
        t = os.times()
        return t.children_user + t.children_system   # 끝난 하위 프로세스의 CPU (Windows는 0)

    def start(self):
        self.w0, self.c0 = time.perf_counter(), time.process_time()
        self.cc0 = self._child_cpu() if self.children else 0.0
        if self.proc:
            self.start_rss = self._rss()
            self.peak = self.start_rss
            self._t = threading.Thread(target=self._sample, daemon=True)
            self._t.start()
        return self

    def stop(self):
        self.wall = time.perf_counter() - self.w0
        self.cpu = time.process_time() - self.c0
        if self.children:
            self.cpu += self._child_cpu() - self.cc0
        if self._t:
            self._stop.set()
            self._t.join()
            try:
                self.peak = max(self.peak, self._rss())
            except Exception:
                pass
        return self

    __enter__ = start

    def __exit__(self, *exc):
        self.stop()

    def result(self):
        r = dict(wall_sec=round(self.wall, 3), cpu_sec=round(self.cpu, 3),
                 cpu_util=round(self.cpu / self.wall, 2) if self.wall else None)
        if self.proc:
            r.update(peak_rss_mb=round(self.peak / 1e6, 1), added_mb=round((self.peak - self.start_rss) / 1e6, 1))
        return r


def machine_info():
    info = dict(platform=platform.platform(), machine=platform.machine(), cpu_count=os.cpu_count(),
                python=platform.python_version())
    if psutil:
        info["ram_gb"] = round(psutil.virtual_memory().total / 1e9, 1)
    return info


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 제목 계층
ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ"
HEADING_PATTERNS = [
    (1, re.compile(r"^(제\s*\d+\s*[장편부]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\s*\.?|[IVX]{1,4}\s*\.)\s*\S")),
    (2, re.compile(r"^\d{1,2}\s*\.\s+(?!\d)\S")),            # 1. 추진배경 (점 뒤 띄어쓰기 필수)
    (3, re.compile(r"^[가-하]\s*\.\s+\S")),                   # 가. 사업명 ("다.(…" 같은 줄바꿈 조각 제외)
    (4, re.compile(r"^\d{1,2}\s*\)\s*\S")),                    # 1) ...
    (5, re.compile(r"^[가-하]\s*\)\s*\S")),                    # 가) ...
    (6, re.compile(r"^\(\s*\d{1,2}\s*\)\s*\S")),               # (1) ...
]
DECIMAL = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s+\S")    # 1.1 / 1.1.1
TOC_LINE = re.compile(r"((·{3,}|\.{4,}|…{2,}|ㆍ{3,}).{0,3}|\S\s{3,})\d{1,3}\s*$")   # 점선 또는 긴 공백 뒤 쪽 번호
ITEM_START = re.compile(r"^\s*(\d{1,2}\s*[.)]\s|[가-하]\s*[.)]\s|\(\s*\d{1,2}\s*\)|[①-⑳])")
SENTENCE_END = re.compile(r"(다|함|음|임|됨|요|것)\s*[.。]?\s*$")
PAGE_NUM = re.compile(r"^[-–—]\s*\d{1,4}\s*[-–—]$")


def heading_level(text, strong=False):
    """번호 패턴으로 제목 수준(1~6)을 추정. 문장으로 끝나거나 길면 제목이 아님.
    strong=True면(글자가 크거나 굵거나 제목 스타일) 번호가 없어도 짧은 줄을 제목으로 봄."""
    t = text.strip()
    if not t or len(t) > 60 or TOC_LINE.search(t):
        return None
    if SENTENCE_END.search(t) and len(t) > 15:
        return None
    m = DECIMAL.match(t)
    if m:
        rest = t[m.end(1):]
        if not re.search(r"[가-힣a-z]", rest):      # "5.94 BBB°", "3.5 4.0" 같은 표 숫자는 제목 아님
            return None
        if re.match(r"\s*[A-D]{1,3}\s*[+\-°0]?(\s|,|$)", rest):   # 신용등급 표 "5.6 CCC+ 이하"
            return None
        return min(6, m.group(1).count(".") + 2)
    for level, pat in HEADING_PATTERNS:
        if pat.match(t):
            if level >= 4 and not strong:   # 1) 가) (1) 은 본문 목록인 경우가 많아 강조가 있을 때만 제목
                return None
            if level >= 3 and (len(t) > 30 or ":" in t):   # "가. 긴 문장", "다. 납품기간 : …" = 본문 항목
                return None
            if level == 2 and len(t) > 40:
                return None
            return level
    return None


class SectionTracker:
    """제목이 나올 때마다 경로를 갱신하고, 요소마다 현재 경로를 붙임."""

    def __init__(self):
        self.stack = []      # [(level, title)]
        self.sections = []

    def heading(self, level, title, element_id):
        while self.stack and self.stack[-1][0] >= level:
            self.stack.pop()
        self.stack.append((level, title.strip()))
        sid = f"s{len(self.sections) + 1:04d}"
        self.sections.append(dict(id=sid, level=level, title=title.strip(), path=self.path(), element_id=element_id))
        return sid

    def path(self):
        return [t for _, t in self.stack]


# ---------------------------------------------------------------- 캡션
CAPTION = re.compile(r"^\s*(<\s*(그림|표|도표|사진)\s*[\d\-.]*\s*>|\[\s*(그림|표)\s*[\d\-.]*\s*\]|"
                     r"(그림|표|도표|사진)\s*\d+[\-.\d]*\s*[.:)]?\s|(Figure|Fig\.|Table)\s*\d+)", re.I)


def is_caption(text):
    return bool(text) and len(text) <= 120 and bool(CAPTION.match(text))


def caption_kind(text):
    t = text or ""
    if re.match(r"^\s*[<\[]?\s*(표|Table)", t, re.I):
        return "table"
    return "figure"


# ---------------------------------------------------------------- 자산 저장
class AssetStore:
    """같은 이미지(바이트 해시 기준)는 한 번만 저장하고, 어디에 쓰였는지는 used_by로 기록."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.dir = self.root / "assets"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.items = {}

    def put(self, data: bytes, ext: str, element_id: str, width_px=None, height_px=None):
        sha1 = hashlib.sha1(data).hexdigest()
        ext = (ext or "png").lower().lstrip(".")
        if sha1 not in self.items:
            name = f"{sha1[:16]}.{ext}"
            path = self.dir / name
            if not path.exists():
                tmp = path.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_bytes(data)
                os.replace(tmp, path)
            if width_px is None:
                width_px, height_px = image_size(data)
            self.items[sha1] = dict(id=f"a{len(self.items) + 1:05d}", path=f"assets/{name}", sha1=sha1,
                                    width_px=width_px, height_px=height_px, bytes=len(data), used_by=[])
        self.items[sha1]["used_by"].append(element_id)
        return self.items[sha1]

    def register_file(self, rel_path, sha1, nbytes, width_px, height_px, element_id):
        """다른 프로세스가 이미 저장한 파일을 등록 (PDF 병렬 처리용)."""
        if sha1 not in self.items:
            self.items[sha1] = dict(id=f"a{len(self.items) + 1:05d}", path=rel_path, sha1=sha1,
                                    width_px=width_px, height_px=height_px, bytes=nbytes, used_by=[])
        self.items[sha1]["used_by"].append(element_id)
        return self.items[sha1]

    def list(self):
        return list(self.items.values())


def image_size(data):
    try:
        from PIL import Image
        import io
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None, None


# ---------------------------------------------------------------- 요소 목록
class ElementList:
    def __init__(self):
        self.items = []
        self.sections = SectionTracker()

    def add(self, type_, text="", loc=None, **extra):
        eid = f"e{len(self.items) + 1:05d}"
        el = dict(id=eid, order=len(self.items), type=type_, text=text or "",
                  section_path=self.sections.path(), loc=loc or {})
        el.update({k: v for k, v in extra.items() if v is not None})
        self.items.append(el)
        return el

    def add_heading(self, level, text, loc=None, **extra):
        el = self.add("heading", text, loc, level=level, **extra)
        self.sections.heading(level, text, el["id"])
        el["section_path"] = self.sections.path()
        return el

    def link_captions(self):
        """표·그림 바로 앞/뒤의 캡션 문단("<표 1> ...", "<그림 2> ...")을 연결 (흐름형 문서용)."""
        items = self.items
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
                    if el["type"] == "figure" and not el.get("text"):
                        el["text"] = items[j]["text"]
                    break

    def link_anchors(self):
        """그림·표마다 바로 앞·뒤 글 요소(anchor_before/after)를 연결. 2단계 AI 해석 결과를 문맥에 붙일 때 사용."""
        text_types = {"paragraph", "list_item", "heading"}
        last = None
        pending = []
        for el in self.items:
            if el["type"] in ("figure", "table"):
                key = el["type"]
                el.setdefault(key, {})["anchor_before"] = last
                pending.append(el)
            elif el["type"] in text_types:
                for p in pending:
                    p[p["type"]]["anchor_after"] = el["id"]
                pending = []
                last = el["id"]


def stats_of(elements):
    from collections import Counter
    c = Counter(e["type"] for e in elements)
    return dict(elements=len(elements), by_type=dict(c),
                text_chars=sum(len(e.get("text") or "") for e in elements if e["type"] not in ("table", "figure")),
                tables=c.get("table", 0), figures=c.get("figure", 0),
                figures_with_asset=sum(1 for e in elements if e["type"] == "figure" and e["figure"].get("asset")),
                captions_linked=sum(1 for e in elements if e["type"] in ("figure", "table")
                                    and (e.get("figure") or e.get("table") or {}).get("caption")))


def write_output(out_dir: Path, doc: dict):
    out_dir.mkdir(parents=True, exist_ok=True)
    doc.setdefault("schema", SCHEMA)
    doc["source"]["parsed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path = out_dir / "doc.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    md = to_markdown(doc)
    (out_dir / "doc.md").write_text(md, encoding="utf-8")
    return path


def to_markdown(doc):
    """사람이 훑어보기 위한 미리보기 (원본은 doc.json)."""
    lines = []
    for e in doc["elements"]:
        loc = e.get("loc") or {}
        where = f"p{loc.get('logical_page') or loc.get('page')}" if (loc.get("page") or loc.get("logical_page")) else ""
        if e["type"] == "heading":
            lines.append("\n" + "#" * min(6, e.get("level", 1)) + " " + e["text"])
        elif e["type"] == "table":
            t = e["table"]
            cap = f" — {t['caption']}" if t.get("caption") else ""
            lines.append(f"\n[표 {e['id']} {where}{cap}]\n{t.get('markdown', '')}\n")
        elif e["type"] == "figure":
            f = e["figure"]
            cap = f" — {f['caption']}" if f.get("caption") else ""
            asset = f"({f['asset']})" if f.get("asset") else "(렌더링 필요)" if f.get("needs_render") else ""
            lines.append(f"\n[그림 {e['id']} {f.get('kind', '')} {where}{cap}] {asset}")
            if f.get("inner_text"):
                lines.append(f"> 그림 안 글자: {f['inner_text'][:300]}")
        elif e["type"] == "toc":
            continue
        else:
            prefix = "- " if e["type"] == "list_item" and not re.match(r"^\s*[-–·•○□■◦※*]", e["text"]) else ""
            lines.append(prefix + e["text"])
    return "\n".join(lines) + "\n"


def cells_to_markdown(rows):
    """2차원 목록(병합된 칸은 앞 칸 내용 반복) → markdown 표."""
    if not rows:
        return ""
    ncol = max(len(r) for r in rows)
    norm = [[(c or "").replace("\n", " ").replace("|", "\\|").strip() for c in r] + [""] * (ncol - len(r))
            for r in rows]
    out = ["| " + " | ".join(norm[0]) + " |", "|" + "---|" * ncol]
    out += ["| " + " | ".join(r) + " |" for r in norm[1:]]
    return "\n".join(out)


def grid_from_cells(cells, nrows, ncols):
    """cells([{r,c,rs,cs,text}]) → 병합 칸을 채운 2차원 목록."""
    grid = [["" for _ in range(ncols)] for _ in range(nrows)]
    for cell in cells:
        for r in range(cell["r"], min(nrows, cell["r"] + cell.get("rs", 1))):
            for c in range(cell["c"], min(ncols, cell["c"] + cell.get("cs", 1))):
                grid[r][c] = cell["text"]
    return grid
