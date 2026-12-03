"""
PDF 파서: 사전 훑기 → 쪽별 경로 처리(글·표·그림·스캔) → 합치기 → 공통 JSON

  사전 훑기(prepass)  전체 쪽의 가벼운 특징: 이미지 해시(반복 로고 판단), 선·사각형 수(표 후보),
                      글자 수·큰 이미지(스캔 판단), 글자 크기 분포(본문 크기 → 제목 판단)
  쪽 처리(worker)     두 쪽 모아찍기 분리, 겹쳐 찍은 글자 제거, 표(find_tables), 그림 영역 묶기·렌더링,
                      글 문단 만들기, 스캔 쪽 렌더링(+선택: OCR)
  합치기(merge)       제목 계층, 캡션 연결, 쪽을 넘어가는 표 연결, 그림·표 앞뒤 문단 연결

큰 문서는 쪽 구간(chunk)으로 나눠 여러 프로세스에서 처리합니다.
"""
import faulthandler
import mmap
import json
import multiprocessing as mp
import signal
import tempfile
import threading
from contextlib import contextmanager, nullcontext
import os
import re
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

from pdf_faults import TableFallbackFailed, TableHelperTimeout, table_crash_page
from common import (ITEM_START, PAGE_NUM, TOC_LINE, AssetStore, ElementList, Meter, cells_to_markdown, caption_kind,
                    file_sha256, grid_from_cells, heading_level, is_caption, log, machine_info, stats_of)

TINY_PT = 10            # 한 변이 이보다 작은 이미지 = 조각
SMALL_AREA = 0.01       # 쪽 면적 1% 미만 이미지 = 작은 이미지
MARGIN_BAND = 0.08      # 위·아래 8% = 머리글·바닥글 띠
REPEAT_PAGES = 3        # 3쪽 이상 반복 이미지 = 장식
TEXT_MIN = 30
SCAN_IMG_RATIO = 0.5
GAP = 6                 # 그림 조각을 하나로 묶을 거리(pt)
FIG_MIN_SIDE = 30       # 그림으로 인정할 최소 크기(pt)
FIG_MIN_DRAW = 8        # 이미지 없이 선·도형만으로 그림이라 볼 최소 개수
BULLET = re.compile(r"^\s*([□■○●◦◎▪▫◆◇▶▷►·•※*\-–➀-➉①-⑳]|o\s|ㅇ\s)")
TEXT_FLAGS = getattr(pymupdf, "TEXTFLAGS_TEXT", 0)   # 이미지 바이트를 읽지 않음 (메모리 절약)


# ================================================================ 사전 훑기
def _line_counts(drawings):
    h = v = rects = 0
    for d in drawings:
        for it in d.get("items", []):
            if it[0] == "l":
                p1, p2 = it[1], it[2]
                if abs(p1[1] - p2[1]) < 0.5 and abs(p1[0] - p2[0]) > 5:
                    h += 1
                elif abs(p1[0] - p2[0]) < 0.5 and abs(p1[1] - p2[1]) > 5:
                    v += 1
            elif it[0] == "re":
                rects += 1
    return h, v, rects


def _drawings(page):
    try:
        return page.get_cdrawings()
    except AttributeError:
        return page.get_drawings()


def _open_pdf(path):
    """PDF 열기. 태그 PDF의 구조 트리는 메모리에서만 지운다(원본 파일은 그대로).
    PyMuPDF 2.x 표 찾기(레이아웃 모델)가 일부 태그 PDF에서 MuPDF 내부 오류(segfault)로 프로세스째 죽는 문제 회피."""
    doc = pymupdf.open(str(path))
    try:
        cat = doc.pdf_catalog()
        if cat > 0 and doc.xref_get_key(cat, "StructTreeRoot")[0] != "null":
            doc.xref_set_key(cat, "StructTreeRoot", "null")
    except Exception:
        pass
    return doc


def prepass(path):
    doc = _open_pdf(path)
    pages, img_pages, sizes = [], defaultdict(set), Counter()
    for i, page in enumerate(doc):
        W, H = page.rect.width, page.rect.height
        chars = 0
        for b in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
            for ln in b.get("lines", []):
                for sp in ln["spans"]:
                    n = len(sp["text"].strip())
                    chars += n
                    sizes[round(sp["size"], 1)] += n
        big = 0.0
        for im in page.get_image_info(hashes=True):
            x0, y0, x1, y1 = im["bbox"]
            big = max(big, max(0, min(x1, W) - max(x0, 0)) * max(0, min(y1, H) - max(y0, 0)) / (W * H))
            dg = im.get("digest")
            img_pages[dg.hex() if isinstance(dg, bytes) else str(dg)].add(i)
        h, v, rects = _line_counts(_drawings(page))
        pages.append(dict(chars=chars, big_img=big, table_cand=(h >= 3 and v >= 2) or rects >= 6,
                          scan=chars < TEXT_MIN and big >= SCAN_IMG_RATIO))
    repeated = {d for d, p in img_pages.items() if len(p) >= REPEAT_PAGES}
    body = sizes.most_common(1)[0][0] if sizes else 10.0
    n = doc.page_count
    doc.close()
    return dict(pages=pages, repeated=repeated, body_size=body, page_count=n)


# ================================================================ 쪽 처리
def _rect_inter(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _inside(inner, outer, tol=2):
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] - tol <= cx <= outer[2] + tol and outer[1] - tol <= cy <= outer[3] + tol


def _expand(r, g):
    return (r[0] - g, r[1] - g, r[2] + g, r[3] + g)


def _cluster(boxes, gap=GAP):
    """겹치거나 가까운 상자들을 하나로 묶음(union-find)."""
    n = len(boxes)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    ex = [_expand(b["bbox"], gap) for b in boxes]
    order = sorted(range(n), key=lambda i: ex[i][0])
    for a_i, i in enumerate(order):
        for j in order[a_i + 1:]:
            if ex[j][0] > ex[i][2]:
                break
            if _rect_inter(ex[i], ex[j]):
                parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(boxes[i])
    out = []
    for g in groups.values():
        out.append(dict(bbox=(min(b["bbox"][0] for b in g), min(b["bbox"][1] for b in g),
                              max(b["bbox"][2] for b in g), max(b["bbox"][3] for b in g)),
                        n_img=sum(b["kind"] == "img" for b in g), n_draw=sum(b["kind"] == "draw" for b in g),
                        n_simple=sum(bool(b.get("simple")) for b in g),
                        img_boxes=[b["bbox"] for b in g if b["kind"] == "img"]))
    return out


def _trim_image_box(bb, lines):
    """보이는 영역보다 크게 잡힌(잘라 쓴) 이미지: 안쪽에 글줄이 4개 이상 지나가면, 글이 없는 가장 큰
    세로 구간으로 상자를 줄임 (래스터 이미지 위에 글을 겹쳐 쓰는 경우는 드묾)."""
    prose = sorted((ln["bbox"] for ln in lines if _inside(ln["bbox"], bb, 0)), key=lambda b: b[1])
    if len(prose) < 4:
        return bb
    edges = [bb[1]] + [y for b in prose for y in (b[1], b[3])] + [bb[3]]
    gaps = [(edges[i + 1] - edges[i], edges[i], edges[i + 1]) for i in range(0, len(edges) - 1, 2)]
    h, y0, y1 = max(gaps)
    return (bb[0], y0, bb[2], y1) if h >= 40 else bb


def _lines(page, clip):
    """글줄 목록.
    - 겹쳐 찍은 같은 글자(굵게 보이려는 인쇄) 제거
    - 같은 기준선에서 붙어 있거나 겹친 조각을 한 줄로 합치고 글자 x 위치 순서로 다시 배열
      (한글에서 저장한 PDF는 "분담금을 [3]회", "제[1]항", "안전[·]보건"처럼 숫자·기호가 따로 떨어진 조각으로
       저장돼 그냥 이어 붙이면 문장 중간이 빠지거나 끝에 붙음)"""
    d = page.get_text("rawdict", clip=clip, flags=TEXT_FLAGS)
    raw, seen, dup = [], defaultdict(list), 0
    for bno, b in enumerate(d["blocks"]):
        for ln in b.get("lines", []):
            chars = [(ch["bbox"][0], ch["bbox"][2], ch["c"]) for sp in ln["spans"] for ch in sp.get("chars", [])]
            text = "".join(c for _, _, c in chars)
            if not text.strip():
                continue
            x0, y0, x1, y1 = ln["bbox"]
            key = text.strip()
            if any(abs(x0 - a) < 2.5 and abs(y0 - c) < 2.5 for a, c in seen[key]):
                dup += 1
                continue
            seen[key].append((x0, y0))
            size = max(sp["size"] for sp in ln["spans"])
            bold = any((sp["flags"] & 16) or "bold" in sp["font"].lower() or "headline" in sp["font"].lower()
                       for sp in ln["spans"])
            base = ln["spans"][0]["origin"][1] if ln["spans"] else y1
            raw.append(dict(bbox=[x0, y0, x1, y1], chars=chars, size=size, bold=bold, block=bno, base=base))
    # 같은 기준선 조각 합치기
    raw.sort(key=lambda r: (round(r["base"]), r["bbox"][0]))
    merged = []
    for r in raw:
        h = next((m for m in reversed(merged[-6:]) if abs(m["base"] - r["base"]) < 1.0
                  and abs(m["size"] - r["size"]) <= max(1.0, m["size"] * 0.2)
                  and r["bbox"][0] <= m["bbox"][2] + m["size"] * 0.6
                  and r["bbox"][2] >= m["bbox"][0] - m["size"] * 0.6), None)
        if h is None:
            merged.append(r)
            continue
        h["chars"] += r["chars"]
        h["bbox"] = [min(h["bbox"][0], r["bbox"][0]), min(h["bbox"][1], r["bbox"][1]),
                     max(h["bbox"][2], r["bbox"][2]), max(h["bbox"][3], r["bbox"][3])]
        h["bold"] = h["bold"] or r["bold"]
        h["pieces"] = h.get("pieces", 1) + 1
    lines = []
    for m in merged:
        chars = m["chars"]
        if m.get("pieces"):
            chars = sorted(chars, key=lambda c: c[0])
            out = []
            for c in chars:                     # 합친 조각끼리 같은 자리에 같은 글자 → 하나만
                if out and out[-1][2] == c[2] and abs(out[-1][0] - c[0]) < 0.5:
                    continue
                out.append(c)
            chars = out
        text = "".join(c for _, _, c in chars)
        if m.get("pieces"):
            text = re.sub(r" {2,}", " ", text)
        lines.append(dict(bbox=tuple(m["bbox"]), text=text, size=m["size"], bold=m["bold"], block=m["block"]))
    lines.sort(key=lambda ln: (ln["block"], ln["bbox"][1], ln["bbox"][0]))
    return lines, dup


def _split_two_up(page, lines):
    """두 쪽 모아찍기: 가로 쪽 아래쪽 띠에 '- N -' 쪽 번호가 왼쪽·오른쪽 반에 하나씩 있으면 둘로 나눔."""
    W, H = page.rect.width, page.rect.height
    marks = [ln for ln in lines if PAGE_NUM.match(ln["text"].strip()) and ln["bbox"][1] >= H * 0.85]
    left = [m for m in marks if (m["bbox"][0] + m["bbox"][2]) / 2 < W / 2]
    right = [m for m in marks if (m["bbox"][0] + m["bbox"][2]) / 2 >= W / 2]
    num = lambda m: int(re.sub(r"\D", "", m["text"]))  # noqa: E731
    if W > H and left and right:
        return [dict(clip=(0, 0, W / 2, H), half="L", logical=num(left[0])),
                dict(clip=(W / 2, 0, W, H), half="R", logical=num(right[0]))], marks
    return [dict(clip=(0, 0, W, H), half=None, logical=num(marks[0]) if marks else None)], marks


def _area(r):
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1]) if r else 0.0


def _inter_box(a, b):
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


# File-job children alone receive this private directory from the supervisor.
# One report per PID, including spawned chunk workers. Only the four-byte
# physical page number changes on the ordinary table-detection path.
_FAULT_DIR = os.environ.get("PTSSAM_PDF_FAULT_DIR")
_fault_stream = None
_fault_page = None


def _record_table_page(number):
    global _fault_stream, _fault_page
    if _fault_page is None:
        stream = (Path(_FAULT_DIR) / f"{os.getpid()}.fault").open("x+b", buffering=0)
        try:
            stream.write(bytes(4))
            slot = mmap.mmap(stream.fileno(), 4)
            faulthandler.enable(file=stream, all_threads=False)
        except BaseException:
            stream.close()
            raise
        _fault_stream, _fault_page = stream, slot
    _fault_page[:] = number.to_bytes(4, "big")


def _native_find_tables(page, options):
    # The report consumer requires THIS frame in the faulting thread.
    return page.find_tables(**options)


def _find_tables(page, layout_off=False):
    """find_tables 결과를 공통 형태로. 2행·2열 미만이거나 글자가 없는 표는 버림."""
    out = []
    options = {"use_layout": False} if layout_off else {}
    if _FAULT_DIR:
        try:
            _record_table_page(page.number + 1)
        except (OSError, ValueError):
            # Missing diagnostics must neither change extraction nor reuse a stale page.
            finder = page.find_tables(**options)
        else:
            finder = _native_find_tables(page, options)
    else:
        finder = page.find_tables(**options)
    for t in finder.tables:
        if t.row_count < 2 or t.col_count < 2:
            continue
        cells, nr, nc, merged = _table_cells(t)
        if not any(c["text"] for c in cells):
            continue
        out.append(dict(bbox=tuple(t.bbox), cells=cells, rows=nr, cols=nc, merged=merged,
                        markdown=cells_to_markdown(grid_from_cells(cells, nr, nc))))
    return out


def _find_tables_in(page, rect, layout_off=False):
    """쪽의 일부 영역에서만 표 찾기. (find_tables의 clip은 영역 밖 선까지 써서 좌우 표가 붙음 →
    잠시 cropbox를 그 영역으로 바꿔 찾고, 좌표를 원래 쪽 기준으로 되돌림)"""
    if page.rotation:
        return []
    orig = pymupdf.Rect(page.cropbox)
    r = pymupdf.Rect(rect) & pymupdf.Rect(page.mediabox)
    if r.is_empty:
        return []
    page.set_cropbox(r)
    try:
        found = _find_tables(page, layout_off)
    finally:
        page.set_cropbox(orig)
    for tb in found:
        b = tb["bbox"]
        tb["bbox"] = (b[0] + r.x0, b[1] + r.y0, b[2] + r.x0, b[3] + r.y0)
    return found


def _page_tables(page, clips, layout_off=False):
    tables, counts = [], {}
    try:
        tables = _find_tables(page, layout_off)
        mid = page.rect.width / 2
        if len(clips) > 1 and any(t["bbox"][0] < mid - 5 < mid + 5 < t["bbox"][2] for t in tables):
            tables = []
            for clip in clips:
                tables += _find_tables_in(page, clip, layout_off)
            counts["two_up_table_resplit"] = 1
    except Exception:
        if layout_off:
            raise  # Never silently complete a recovery that could not extract its tables.
        counts["table_errors"] = 1
    return tables, counts


def _table_server(path, directory, channel):
    global _FAULT_DIR
    _FAULT_DIR = directory
    with channel, pymupdf.open(path) as document:
        # 태그 PDF는 레이아웃 모델 표 찾기에서 segfault가 날 수 있어 처음부터 끈다
        try:
            cat = document.pdf_catalog()
            tagged = cat > 0 and document.xref_get_key(cat, "StructTreeRoot")[0] != "null"
        except Exception:
            tagged = False  # 카탈로그를 못 읽으면 기존 방식(레이아웃 모델 사용)으로 둔다
        while True:
            try:
                request = channel.recv_bytes()
            except EOFError:
                return
            number, clips = json.loads(request)
            try:
                result = _page_tables(document[number], clips, layout_off=tagged)
            except Exception:
                # 태그 PDF(layout_off)에서 표 추출 중 예외가 난 쪽. 빈 표로 넘기면 배점표 등이 빠진 채
                # 임베딩까지 가므로, null 로 알려 부모가 이 쪽 번호로 TableFallbackFailed 를 내게 한다.
                # (표가 없는 쪽은 예외 없이 빈 목록이 온다. 태그 없는 PDF 는 _page_tables 가 예외를 삼킨다)
                result = None
            channel.send_bytes(json.dumps(result, ensure_ascii=False).encode())


@contextmanager
def _table_deadline(process, seconds, physical_page):
    # poll() only guarantees that part of the reply is readable. Killing the
    # helper also unblocks a partial frame, a blocked send, or an EOF-before-exit.
    expired = threading.Event()

    def stop_helper():
        expired.set()
        process.kill()

    timer = threading.Timer(seconds, stop_helper)
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        timer.join()
        if expired.is_set():
            raise TableHelperTimeout(physical_page) from None


@contextmanager
def _isolated_table_reader(path):
    # Keep the original document open in a reusable child. Requests contain only
    # a physical page index and its clips; completed pages never need replay.
    timeout = int(os.environ.get("FILE_PARSING_TABLE_TIMEOUT_SECONDS", "60"))
    if not 1 <= timeout <= 86400:
        raise ValueError("FILE_PARSING_TABLE_TIMEOUT_SECONDS must be between 1 and 86400")
    ctx = mp.get_context("spawn")
    process = channel = None

    def close():
        nonlocal process, channel
        if channel is not None:
            channel.close()
            channel = None
        if process is not None:
            if process.pid is not None:
                if process.is_alive():
                    process.kill()
                process.join()
            process.close()
            process = None

    with tempfile.TemporaryDirectory(dir=_FAULT_DIR) as directory:
        def read(page, clips):
            nonlocal process, channel
            if process is None:
                channel, peer = ctx.Pipe()
                process = ctx.Process(target=_table_server, args=(path, directory, peer))
                try:
                    process.start()
                finally:
                    peer.close()
            number = page.number + 1
            with _table_deadline(process, timeout, number):
                try:
                    channel.send_bytes(json.dumps((page.number, clips)).encode())
                    reply = channel.recv_bytes()
                except (EOFError, BrokenPipeError, ConnectionResetError):
                    process.join()
                    reply = None
            if reply is not None:
                result = json.loads(reply)
                if result is None:
                    raise TableFallbackFailed(number)
                tables, counts = result
                return tables, counts, False
            report = Path(directory) / f"{process.pid}.fault"
            confirmed = (process.exitcode == -signal.SIGSEGV and report.is_file()
                         and table_crash_page(report) == number)
            report.unlink(missing_ok=True)
            close()
            if not confirmed:
                raise RuntimeError("PDF table reader exited without a matching fault witness")
            # Parent chunk still owns this exact page of the original document.
            try:
                tables, counts = _page_tables(page, clips, layout_off=True)
            except Exception:
                raise TableFallbackFailed(number) from None
            return tables, counts, True

        try:
            yield read
        finally:
            close()


def _table_item(tb, loc_base):
    return (tb["bbox"][1], tb["bbox"][0], dict(
        type="table", text=tb["markdown"], loc=dict(loc_base, bbox=[round(x, 1) for x in tb["bbox"]]),
        table=dict(rows=tb["rows"], cols=tb["cols"], cells=tb["cells"], markdown=tb["markdown"],
                   method=tb.get("method", "pymupdf.find_tables"), has_merged=tb["merged"],
                   needs_refine=tb["merged"])))


def _table_cells(t):
    """PyMuPDF 표 → 칸 목록(병합 칸 추정). extract()에서 None은 병합으로 가려진 칸."""
    rows = t.extract()
    nr, nc = len(rows), max((len(r) for r in rows), default=0)
    cells, covered, merged = [], set(), False
    for r in range(nr):
        for c in range(nc):
            if (r, c) in covered:
                continue
            v = rows[r][c] if c < len(rows[r]) else None
            if v is None:
                merged = True
                continue
            cs = 1
            while c + cs < nc and (rows[r][c + cs] if c + cs < len(rows[r]) else None) is None \
                    and (r, c + cs) not in covered:
                cs += 1
            rs = 1
            while r + rs < nr and all((rows[r + rs][k] if k < len(rows[r + rs]) else None) is None
                                      for k in range(c, c + cs)):
                rs += 1
            for rr in range(r, r + rs):
                for cc in range(c, c + cs):
                    covered.add((rr, cc))
            if rs > 1 or cs > 1:
                merged = True
            cells.append(dict(r=r, c=c, rs=rs, cs=cs, text=(v or "").strip()))
    return cells, nr, nc, merged


def _join_lines(lines, right_edge):
    """줄을 문단 글로 합침. 한글 단어가 줄 끝에서 잘린 경우는 띄어쓰기 없이 붙임."""
    out = ""
    for k, ln in enumerate(lines):
        t = ln["text"].strip()
        if not out:
            out = t
            continue
        prev = lines[k - 1]
        wrapped = prev["bbox"][2] >= right_edge - 6
        if wrapped and re.search(r"[가-힣]$", out) and re.match(r"^[가-힣]", t):
            out += t
        else:
            out += " " + t
    return out


def _paragraphs(lines):
    """줄을 위→아래로 이어 문단으로 묶음: 글머리·번호로 시작하거나 줄 간격이 벌어지면 새 문단.
    (한글 PDF는 줄마다 블록이 따로 잡히는 경우가 많아 블록 경계는 쓰지 않음)"""
    paras, cur = [], []
    for ln in sorted(lines, key=lambda x: (round(x["bbox"][1], 1), x["bbox"][0])):
        if cur:
            prev = cur[-1]
            gap = ln["bbox"][1] - prev["bbox"][3]
            same_row = abs(ln["bbox"][1] - prev["bbox"][1]) < 2
            starts_new = (BULLET.match(ln["text"]) or ITEM_START.match(ln["text"])
                          or heading_level(ln["text"], True) is not None
                          or gap > max(3, prev["size"] * 0.8) or (same_row and ln["bbox"][0] - prev["bbox"][2] > 20)
                          or ln["bbox"][1] < prev["bbox"][1] - 2)
            if starts_new:
                paras.append(cur)
                cur = []
        cur.append(ln)
    if cur:
        paras.append(cur)
    return paras


def _render(page, bbox, dpi, asset_dir):
    import hashlib
    r = pymupdf.Rect(*_expand(bbox, 3)) & page.rect
    pix = page.get_pixmap(clip=r, dpi=dpi)
    data = pix.tobytes("png")
    sha1 = hashlib.sha1(data).hexdigest()
    name = f"{sha1[:16]}.png"
    path = Path(asset_dir) / name
    if not path.exists():
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    return dict(sha1=sha1, path=f"assets/{name}", bytes=len(data), width_px=pix.width, height_px=pix.height)


_OCR = None


def _ocr_engine():
    global _OCR
    if _OCR is None:
        try:
            from rapidocr import RapidOCR
            _OCR = ("v3", RapidOCR())
        except Exception:
            try:
                from rapidocr_onnxruntime import RapidOCR
                _OCR = ("v1", RapidOCR())
            except Exception:
                _OCR = ("none", None)
    return _OCR


def _ocr(png_path):
    kind, eng = _ocr_engine()
    if eng is None:
        return None
    out = eng(str(png_path))
    if kind == "v3":
        return [dict(text=t, box=b.tolist() if hasattr(b, "tolist") else b, score=float(s))
                for t, b, s in zip(out.txts or [], out.boxes if out.boxes is not None else [], out.scores or [])]
    res, _ = out
    return [dict(text=r[1], box=r[0], score=float(r[2])) for r in (res or [])]


def process_page(doc, pno, pre, opts, asset_dir, table_reader=None):
    """쪽 하나 → 가상 쪽(모아찍기면 2개)별 요소 목록. 요소 id는 합치기 단계에서 붙임."""
    page = doc[pno]
    T = Counter()
    W, H = page.rect.width, page.rect.height
    info = pre["pages"][pno]
    skipped = Counter()

    t0 = time.perf_counter()
    all_lines, dup = _lines(page, page.rect)
    skipped["duplicate_text_spans"] += dup
    vpages, marks = _split_two_up(page, all_lines)
    skipped["page_numbers"] += len(marks)
    mark_ids = {id(m) for m in marks}
    T["text"] += time.perf_counter() - t0

    t0 = time.perf_counter()
    images = []
    for im in page.get_image_info(hashes=True):
        dg = im.get("digest")
        dg = dg.hex() if isinstance(dg, bytes) else str(dg)
        x0, y0, x1, y1 = im["bbox"]
        bb = (max(x0, 0), max(y0, 0), min(x1, W), min(y1, H))
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        if w <= 0 or h <= 0:
            continue
        if min(w, h) < TINY_PT:
            skipped["tiny_images"] += 1
        elif dg in pre["repeated"]:
            skipped["repeated_images"] += 1
        elif bb[3] <= H * MARGIN_BAND or bb[1] >= H * (1 - MARGIN_BAND):
            skipped["header_footer_images"] += 1
        else:
            images.append(dict(bbox=bb, kind="img", raw=True))
    drawings = []
    for d in _drawings(page):
        r = d.get("rect")
        if r is None:
            continue
        bb = tuple(r)
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        if w >= W * 0.9 or h >= H * 0.9:     # 쪽 테두리
            continue
        simple = d.get("fill") is None and all(
            it[0] == "re" or (it[0] == "l" and (abs(it[1][0] - it[2][0]) < 0.5 or abs(it[1][1] - it[2][1]) < 0.5))
            for it in d.get("items", []))
        drawings.append(dict(bbox=bb, kind="draw", simple=simple))
    T["figure"] += time.perf_counter() - t0

    # ---- 표: 쪽당 한 번 찾고 가상 쪽에 나눠 줌.
    #      모아찍기 쪽은 반쪽마다 따로 찾음 (쪽 전체로 찾으면 좌우 표가 하나로 붙어 어느 반쪽에도 못 들어감)
    page_tables = []
    recovered = False
    if info["table_cand"] and not info["scan"]:
        t0 = time.perf_counter()
        clips = [tuple(vp["clip"]) for vp in vpages]
        if table_reader is None:
            page_tables, counts = _page_tables(page, clips)
        else:
            page_tables, counts, recovered = table_reader(page, clips)
        skipped.update(counts)
        T["table"] += time.perf_counter() - t0

    out_vpages = []
    for vp in vpages:
        clip = vp["clip"]
        varea = (clip[2] - clip[0]) * (clip[3] - clip[1])
        lines = [ln for ln in all_lines if id(ln) not in mark_ids and _inside(ln["bbox"], clip, 0)]
        items = []   # (y0, x0, element-dict)
        loc_base = dict(page=pno + 1, logical_page=vp["logical"], half=vp["half"])

        # ---- 스캔 쪽: 쪽 전체를 그림으로 + 선택 OCR
        if info["scan"]:
            t0 = time.perf_counter()
            asset = _render(page, clip, opts["dpi"], asset_dir)
            T["figure"] += time.perf_counter() - t0
            el = dict(type="figure", text="", loc=dict(loc_base, bbox=list(clip)),
                      figure=dict(kind="scan", asset_meta=asset, width_pt=clip[2] - clip[0],
                                  height_pt=clip[3] - clip[1]))
            items.append((clip[1], clip[0], el))
            if opts["ocr"]:
                t0 = time.perf_counter()
                res = _ocr(Path(asset_dir) / Path(asset["path"]).name)
                T["ocr"] += time.perf_counter() - t0
                if res is None:
                    el["pending_ocr"] = True
                else:
                    txt = "\n".join(r["text"] for r in res if r["score"] >= 0.5)
                    items.append((clip[1] + 0.1, clip[0], dict(type="ocr_text", text=txt,
                                                              loc=dict(loc_base, bbox=list(clip)),
                                                              ocr=dict(lines=len(res)))))
            else:
                el["pending_ocr"] = True
            # 글 레이어가 조금이라도 있으면 아래에서 글로도 처리

        # ---- 표
        tables = [tb for tb in page_tables if _inside(tb["bbox"], clip, 1)]
        for tb in tables:
            items.append(_table_item(tb, loc_base))
        table_boxes = [tb["bbox"] for tb in tables]

        # ---- 그림 영역 (스캔 쪽 제외)
        figures = []
        if not info["scan"]:
            t0 = time.perf_counter()
            boxes = [b for b in images + drawings
                     if _inside(b["bbox"], clip, 0) and not any(_inside(b["bbox"], tb) for tb in table_boxes)]
            free_lines = [ln for ln in lines if not any(_inside(ln["bbox"], tb) for tb in table_boxes)]
            for b in boxes:
                if b["kind"] == "img":
                    b["bbox"] = _trim_image_box(b["bbox"], free_lines)
            for cl in _cluster(boxes):
                bb = cl["bbox"]
                n_inner = sum(1 for ln in free_lines if _inside(ln["bbox"], bb, 1))
                if cl["n_img"] == 0 and n_inner >= 3 and cl["n_draw"] / n_inner < 5:
                    skipped["text_frames"] += 1          # 글 상자·본문 테두리·선 표 (그림 아님)
                    continue
                if cl["n_img"] == 0 and n_inner >= 1 and cl["n_draw"] <= 20:
                    skipped["text_frames"] += 1          # 선·도형 20개 이하 + 글 = 제목 상자·글 상자 (그림 아님)
                    continue
                if cl["n_img"] and n_inner >= 6:          # 글이 많은 영역 안의 이미지 → 이미지 부분만
                    ib = cl["img_boxes"]
                    bb = (min(b[0] for b in ib), min(b[1] for b in ib), max(b[2] for b in ib), max(b[3] for b in ib))
                    cl = dict(cl, bbox=bb, n_draw=0)
                w, h = bb[2] - bb[0], bb[3] - bb[1]
                if min(w, h) < FIG_MIN_SIDE:
                    continue
                if cl["n_img"] == 0 and (cl["n_draw"] < FIG_MIN_DRAW or w * h < varea * 0.02):
                    continue
                if cl["n_img"] and w * h < varea * SMALL_AREA:
                    continue
                if any(_inside(bb, tb) for tb in table_boxes):
                    continue
                if cl["n_img"] == 0:
                    area = w * h
                    # 채움 없는 가로·세로 선 20개 이하 = 표 칸 테두리(쪽을 넘어온 표의 빈 칸 등) → 그림 아님
                    if cl["n_draw"] <= 20 and cl["n_simple"] == cl["n_draw"]:
                        skipped["line_frames"] += 1
                        continue
                    # 표 테두리만 묶인 영역: 안쪽 대부분이 이미 찾은 표 → 그림 아님
                    if sum(_area(_inter_box(bb, tb)) for tb in table_boxes) >= area * 0.5:
                        skipped["table_frames"] += 1
                        continue
                figures.append(cl)
            for cl in figures:
                bb = cl["bbox"]
                inner = [ln for ln in lines if _inside(ln["bbox"], bb, 1)]
                for ln in inner:
                    ln["_in_figure"] = True
                inner_txt = " ".join(dict.fromkeys(ln["text"].strip() for ln in inner))
                # 장 제목 막대: 도형 위에 "Ⅰ 사업 안내"처럼 짧은 장 번호+제목만 있으면 그림이 아니라 제목
                m = re.match(r"^([IVX]{1,4}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+)\s*\.?\s*(\S.{0,25})$", inner_txt)
                m2 = None if m else re.match(r"^(\S.{0,25}?)\s+([IVX]{1,4}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+)$", inner_txt)   # "사업 개요 Ⅰ"
                if cl["n_img"] == 0 and (m or m2):
                    num, title = (m.group(1), m.group(2)) if m else (m2.group(2), m2.group(1))
                    items.append((bb[1], bb[0], dict(type="heading", level=1, text=f"{num}. {title}",
                                                     loc=dict(loc_base, bbox=[round(x, 1) for x in bb], title_box=True),
                                                     style=dict(font_size=None, bold=True))))
                    continue
                asset = _render(page, bb, opts["dpi"], asset_dir)
                kind = "vector" if cl["n_img"] == 0 else ("raster" if cl["n_draw"] < FIG_MIN_DRAW else "mixed")
                items.append((bb[1], bb[0], dict(
                    type="figure", text="", loc=dict(loc_base, bbox=[round(x, 1) for x in bb]),
                    figure=dict(kind=kind, asset_meta=asset, width_pt=round(bb[2] - bb[0], 1),
                                height_pt=round(bb[3] - bb[1], 1),
                                inner_text=inner_txt[:2000],
                                parts=dict(images=cl["n_img"], drawings=cl["n_draw"])))))
            # 표 칸 안의 이미지(요구사항 표 안 구성도 등): 표 글자는 표에 그대로 두고 이미지만 그림으로 남김
            for tb in table_boxes:
                tb_imgs = [b for b in images if _inside(b["bbox"], tb) and _inside(b["bbox"], clip, 0)]
                for cl in _cluster(tb_imgs):
                    bb = _inter_box(cl["bbox"], tb)
                    w, h = bb[2] - bb[0], bb[3] - bb[1]
                    if min(w, h) < FIG_MIN_SIDE or w * h < varea * SMALL_AREA:
                        continue
                    asset = _render(page, bb, opts["dpi"], asset_dir)
                    items.append((bb[1], bb[0], dict(
                        type="figure", text="", loc=dict(loc_base, bbox=[round(x, 1) for x in bb]),
                        figure=dict(kind="raster", asset_meta=asset, width_pt=round(w, 1), height_pt=round(h, 1),
                                    inner_text="", parts=dict(images=cl["n_img"], drawings=0),
                                    in_table_bbox=[round(x, 1) for x in tb]))))
            T["figure"] += time.perf_counter() - t0

        # ---- 글 문단
        t0 = time.perf_counter()
        body = [ln for ln in lines if not ln.get("_in_figure")
                and not any(_inside(ln["bbox"], tb) for tb in table_boxes)]
        right_edge = max((ln["bbox"][2] for ln in body), default=clip[2])
        for para in _paragraphs(body):
            text = _join_lines(para, right_edge)
            if not text.strip():
                continue
            bb = (min(l["bbox"][0] for l in para), min(l["bbox"][1] for l in para),
                  max(l["bbox"][2] for l in para), max(l["bbox"][3] for l in para))
            size = max(l["size"] for l in para)
            bold = any(l["bold"] for l in para)
            strong = size >= pre["body_size"] * 1.15 or bold
            if TOC_LINE.search(text):
                typ, level = "toc", None
            elif is_caption(text):
                typ, level = "caption", None
            else:
                level = heading_level(text, strong) if len(para) <= 2 else None
                typ = "heading" if level else ("list_item" if BULLET.match(text) else "paragraph")
            el = dict(type=typ, text=text, loc=dict(loc_base, bbox=[round(x, 1) for x in bb]),
                      style=dict(font_size=round(size, 1), bold=bold))
            if level:
                el["level"] = level
            items.append((bb[1], bb[0], el))
        T["text"] += time.perf_counter() - t0

        items.sort(key=lambda x: (round(x[0] / 3), x[1]))
        out_vpages.append(dict(page=pno + 1, logical=vp["logical"], half=vp["half"],
                               elements=[e for _, _, e in items]))
    if recovered:
        out_vpages[0]["table_layout_fallback"] = True
    return out_vpages, T, skipped


def work_chunk(args):
    path, pnos, pre, opts, asset_dir = args
    results, T, skipped, page_ms = [], Counter(), Counter(), {}
    readers = _isolated_table_reader(str(path)) if _FAULT_DIR else nullcontext(None)
    with pymupdf.open(str(path)) as doc, readers as read_tables:
        for pno in pnos:
            p0 = time.perf_counter()
            vps, t, sk = process_page(doc, pno, pre, opts, asset_dir, read_tables)
            page_ms[pno + 1] = round((time.perf_counter() - p0) * 1000, 1)
            results.extend(vps)
            T.update(t)
            skipped.update(sk)
    return results, dict(T), dict(skipped), page_ms, os.getpid()


# ================================================================ 합치기
def _demote_small_headings(vpages):
    """번호 모양만 제목인 본문 목록 걸러내기.
    같은 수준 제목들의 '대표 글자 크기'(그 수준 제목의 20% 이상이 쓰는 크기 중 가장 큰 것)보다
    10% 넘게 작은 제목은 본문 항목으로 내림. 예) 본문 1.(10.7pt) vs 별지 안 '1. ~경우'(7.8pt)"""
    by_level = defaultdict(Counter)
    heads = [el for vp in vpages for el in vp["elements"] if el["type"] == "heading"]
    for el in heads:
        size = (el.get("style") or {}).get("font_size")
        if size:
            by_level[el["level"]][size] += 1
    ref = {}
    for lv, c in by_level.items():
        n = sum(c.values())
        if n < 5:
            continue
        cand = [s for s, k in c.items() if k >= max(2, n * 0.2)]
        ref[lv] = max(cand) if cand else max(c)
    demoted = 0
    for el in heads:
        size = (el.get("style") or {}).get("font_size")
        lv = el["level"]
        if size and lv in ref and size < ref[lv] * 0.9 and not el["loc"].get("title_box"):
            el["type"] = "list_item" if (ITEM_START.match(el["text"]) or BULLET.match(el["text"])) else "paragraph"
            el.pop("level", None)
            el["style"] = dict(el.get("style") or {}, demoted_heading=lv)
            demoted += 1
    return demoted, ref


def merge(vpages, assets: AssetStore):
    E = ElementList()
    prev_last_table = None
    E.demoted_headings, E.heading_size_ref = _demote_small_headings(vpages)
    for vp in vpages:
        els = vp["elements"]
        # 캡션 연결: 표·그림 바로 앞/뒤의 캡션 (같은 가상 쪽, 40pt 이내)
        for k, el in enumerate(els):
            if el["type"] not in ("table", "figure"):
                continue
            for j in (k - 1, k + 1):
                if 0 <= j < len(els) and els[j]["type"] == "caption" and not els[j].get("_used"):
                    cb, eb = els[j]["loc"]["bbox"], el["loc"]["bbox"]
                    dist = eb[1] - cb[3] if j < k else cb[1] - eb[3]
                    if dist <= 40 and caption_kind(els[j]["text"]) == el["type"]:
                        el[el["type"]]["caption"] = els[j]["text"]
                        els[j]["_used"] = True
                        els[j]["caption_of"] = el
                        break
        first_content = True
        for el in els:
            loc = el["loc"]
            if el["type"] == "heading":
                new = E.add_heading(el["level"], el["text"], loc, style=el.get("style"))
            else:
                extra = {k: v for k, v in el.items() if k not in ("type", "text", "loc", "_used", "caption_of")}
                new = E.add(el["type"], el["text"], loc, **extra)
            el["_id"] = new["id"]
            if el["type"] == "caption" and el.get("caption_of"):
                new["caption_of"] = el["caption_of"].get("_id")
            if el["type"] == "figure":
                f = new["figure"]
                meta = f.pop("asset_meta", None)
                if meta:
                    a = assets.register_file(meta["path"], meta["sha1"], meta["bytes"], meta["width_px"],
                                             meta["height_px"], new["id"])
                    f["asset"] = a["path"]
                tbb = f.pop("in_table_bbox", None)
                if tbb:                                   # 표 칸 안 그림 → 그 표의 id
                    host = next((x for x in els if x["type"] == "table" and x.get("_id")
                                 and [round(v, 1) for v in x["loc"]["bbox"]] == tbb), None)
                    f["in_table"] = host["_id"] if host else True
                if new.pop("pending_ocr", False):
                    new["pending_ocr"] = True
                if f.get("inner_text"):
                    new["text"] = ((f.get("caption") or "") + " " + f["inner_text"]).strip()
                elif f.get("caption"):
                    new["text"] = f["caption"]
            # 쪽을 넘어가는 표: 새 쪽 첫 내용이 표이고, 앞 쪽 마지막 요소가 열 수가 같은 표면 이어진 표로 봄
            if el["type"] == "table":
                t = new["table"]
                if first_content and prev_last_table is not None and prev_last_table["table"]["cols"] == t["cols"]:
                    head = E.items[int(prev_last_table["table"].get("group", prev_last_table["id"])[1:]) - 1]
                    t["continued_from"] = prev_last_table["id"]
                    t["group"] = head["id"]
                    head["table"]["group"] = head["id"]
                    head["table"].setdefault("group_members", [head["id"]]).append(new["id"])
                    rows_md = t["markdown"].split("\n")
                    head_md = head["table"].get("markdown_merged", head["table"]["markdown"])
                    head_first = head["table"]["markdown"].split("\n")[0]
                    body_rows = rows_md[2:] if rows_md[0] == head_first else rows_md[:1] + rows_md[2:]
                    head["table"]["markdown_merged"] = head_md + "\n" + "\n".join(body_rows)
            if el["type"] not in ("toc",):
                first_content = False
        content = [e for e in els if e["type"] not in ("toc",)]
        last = content[-1] if content else None
        prev_last_table = E.items[int(last["_id"][1:]) - 1] if last is not None and last["type"] == "table" else None
    E.link_anchors()
    return E


# ================================================================ 진입점
def available_cpus() -> float:
    """컨테이너가 실제로 쓸 수 있는 CPU 수. os.cpu_count()는 노드 코어 수(예: 4)를 돌려주므로
    쿠버네티스 CPU limit(예: 500m)이 걸린 파드에서는 cgroup 할당량을 먼저 본다."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]   # cgroup v2: "50000 100000"
        if quota != "max":
            return int(quota) / int(period)
    except (OSError, ValueError):
        pass
    try:
        quota = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())     # cgroup v1
        period = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
        if quota > 0:
            return quota / period
    except (OSError, ValueError):
        pass
    return float(len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 2))


def default_workers() -> int:
    # 할당량 1.5코어 미만이면 한 프로세스로 처리한다. 0.5코어 파드에서 워커 3개를 띄우면
    # 프로세스마다 PyMuPDF·문서를 다시 열고 CPU를 나눠 써서 CPU 시간이 약 2배, 메모리가 1.2GB까지 늘었다(11/27).
    env = os.environ.get("PTSSAM_PDF_WORKERS", "").strip()
    if env:
        return max(1, int(env))
    return max(1, min(4, int(available_cpus() - 0.5)))


def parse_pdf(path: Path, out_dir: Path, opts):
    total = Meter(sample_children=True).start()
    with Meter() as m_pre:
        pre = prepass(path)
    n = pre["page_count"]
    workers = opts.get("workers") or default_workers()
    table_pages = sum(1 for pg in pre["pages"] if pg["table_cand"])
    # 큰 문서이거나, 표 후보 쪽이 많아(표 인식이 쪽당 약 0.4초) 한 프로세스로는 오래 걸릴 문서는 병렬 처리
    large = n > opts["small_pages"] or table_pages >= opts.get("table_pages_parallel", 30)
    chunk = opts["chunk"]
    out_dir.mkdir(parents=True, exist_ok=True)
    asset_dir = out_dir / "assets"
    asset_dir.mkdir(exist_ok=True)
    jobs = [(str(path), list(range(s, min(n, s + chunk))), pre, opts, str(asset_dir)) for s in range(0, n, chunk)]

    m_pages = Meter(sample_children=True).start()
    results = []
    if large and workers > 1:
        pool = ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn"))
        try:
            futures = {pool.submit(work_chunk, job): k for k, job in enumerate(jobs)}
            results = [None] * len(jobs)
            done_pages = 0
            for future in as_completed(futures):
                k = futures[future]
                results[k] = future.result()
                done_pages += len(jobs[k][1])
                if opts.get("progress"):
                    log(f"    {done_pages}/{n}쪽 처리 ({time.perf_counter() - m_pages.w0:.1f}s)")
        except BaseException:
            # In a file job the supervisor kills the entire dedicated group as
            # soon as the parser sends the terminal status, including nested helpers.
            pool.shutdown(wait=not bool(_FAULT_DIR), cancel_futures=True)
            raise
        else:
            pool.shutdown()
    else:
        for k, job in enumerate(jobs):
            results.append(work_chunk(job))
            if opts.get("progress") and n > chunk:
                log(f"    {min(n, (k + 1) * chunk)}/{n}쪽 처리 ({time.perf_counter() - m_pages.w0:.1f}s)")
    m_pages.stop()

    with Meter() as m_merge:
        vpages, T, skipped, page_ms = [], Counter(), Counter(), {}
        for vps, t, sk, pm, _ in results:
            vpages.extend(vps)
            T.update(t)
            skipped.update(sk)
            page_ms.update(pm)
        assets = AssetStore(out_dir)
        E = merge(vpages, assets)
        if E.demoted_headings:
            skipped["demoted_headings"] += E.demoted_headings
    total.stop()

    els = E.items
    logical = [vp["logical"] for vp in vpages if vp["logical"] is not None]
    two_up = sum(1 for vp in vpages if vp["half"]) // 2
    pm = list(page_ms.values())
    pending = dict(
        ocr_pages=sorted({e["loc"]["page"] for e in els if e.get("pending_ocr")}),
        tables_to_refine=[e["id"] for e in els if e["type"] == "table" and e["table"].get("needs_refine")],
        figures_for_ai=[e["id"] for e in els if e["type"] == "figure" and e["figure"].get("asset")],
    )
    doc = dict(
        source=dict(file=path.name, sha256=file_sha256(path), format="pdf", bytes=path.stat().st_size, pages=n,
                    logical_pages=len(vpages), page_mode="two_up" if two_up else "single",
                    two_up_sheets=two_up, logical_page_range=[min(logical), max(logical)] if logical else None,
                    parser="pdf_parser(pymupdf)", engine="routed", table_candidate_pages=table_pages,
                    size_class="large" if large else "small"),
        sections=E.sections.sections,
        elements=els,
        assets=assets.list(),
        skipped=dict(skipped),
        pending=pending,
        stats=stats_of(els),
        perf=dict(total=total.result(), prepass=m_pre.result(), pages=m_pages.result(), merge=m_merge.result(),
                  route_sec={k: round(v, 2) for k, v in T.items()},
                  workers=workers if (large and workers > 1) else 1, chunk=chunk,
                  page_ms=dict(mean=round(statistics.mean(pm), 1), p90=round(sorted(pm)[int(0.9 * (len(pm) - 1))], 1),
                               max=max(pm)) if pm else None,
                  slowest_pages=sorted(page_ms.items(), key=lambda x: -x[1])[:5],
                  note="route_sec는 모든 프로세스의 합(병렬이면 경과 시간보다 큼)"),
        machine=machine_info(),
    )
    recovered = [vp["page"] for vp in vpages if vp.get("table_layout_fallback")]
    if recovered:
        doc["source"]["table_layout_fallback_pages"] = recovered
    return doc
