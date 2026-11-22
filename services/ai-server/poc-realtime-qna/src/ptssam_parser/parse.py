#!/usr/bin/env python3
"""
문서 파싱 1단계: PDF / HWPX / DOCX / PPTX (+ HWP·DOC 변환) → 공통 JSON(doc.json) + 이미지 자산

설치
  pip install pymupdf psutil pillow            # PDF
  pip install hwp-hwpx-parser olefile          # HWP
  pip install docling                          # DOCX·PPTX (및 실험용 PDF Docling 엔진)
  pip install rapidocr onnxruntime             # 선택: 스캔 쪽 OCR
  HWP: 직접 읽기 (hwp-hwpx-parser, 추가 프로그램 없음)
  DOC·PPT: LibreOffice 필요 → DOCX·PPTX로 변환 후 처리
  HWPX: 추가 설치 없음 (직접 XML 읽기)

사용법
  python parse.py 문서.pdf
  python parse.py ./docs                         # 폴더 안 지원 파일 전부
  python parse.py 문서.pdf --ocr                 # 스캔 쪽 OCR (rapidocr 설치 시)
  python parse.py 문서.pdf --workers 4 --chunk 25
  python parse.py 문서.pdf --small-pages 80      # 이 쪽수 이하면 작은 문서(한 프로세스), 넘으면 병렬

결과 (parse_out/<파일이름>/)
  doc.json   공통 구조 (common.py 맨 위 설명 참고)
  doc.md     사람이 훑어보는 미리보기
  assets/    그림·스캔 쪽 이미지 (해시 이름, 중복 1회 저장)
  콘솔       요약 + 실측 시간·CPU·메모리
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import Meter, file_sha256, log, write_output  # noqa: E402

SUPPORTED = {".pdf", ".hwpx", ".docx", ".pptx", ".hwp", ".doc", ".ppt"}
SOFFICE_CANDIDATES = ["soffice", "libreoffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice",
                      r"C:\Program Files\LibreOffice\program\soffice.exe"]


def find_soffice():
    for c in SOFFICE_CANDIDATES:
        p = shutil.which(c) or (c if Path(c).exists() else None)
        if p:
            return p
    return None


def convert_with_soffice(path: Path, target: str):
    """DOC·PPT → DOCX/PPTX (LibreOffice). HWP는 hwp_parser로 직접 읽음."""
    soffice = find_soffice()
    if not soffice:
        raise RuntimeError("LibreOffice(soffice)를 찾지 못했습니다. DOC·PPT 변환에 필요합니다.")
    tmp = Path(tempfile.mkdtemp(prefix="parse_conv_"))
    m = Meter().start()
    cmd = [soffice, f"-env:UserInstallation={(tmp / 'profile').as_uri()}", "--headless", "--convert-to", target, "--outdir", str(tmp), str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    m.stop()
    outs = list(tmp.glob(f"*.{target.split(':')[0]}"))
    if not outs:
        raise RuntimeError(f"변환 실패: {proc.stderr.strip()[:300] or proc.stdout.strip()[:300]}")
    return outs[0], m.result()


def parse_one(path: Path, a):
    out_dir = Path(a.out) / path.name          # 예: parse_out/RFP_ko_1.pdf/
    if out_dir.exists():
        shutil.rmtree(out_dir)
    ext = path.suffix.lower()
    original = path
    conversion = None
    if ext == ".doc":
        path, conversion = convert_with_soffice(path, "docx")
        ext = ".docx"
    elif ext == ".ppt":
        path, conversion = convert_with_soffice(path, "pptx")
        ext = ".pptx"

    if ext == ".pdf" and a.engine == "docling":
        from docling_flow import parse_with_docling
        doc = parse_with_docling(path, out_dir, kind="pdf")
    elif ext == ".pdf":
        from pdf_parser import parse_pdf
        doc = parse_pdf(path, out_dir, dict(dpi=a.dpi, ocr=a.ocr, workers=a.workers, chunk=a.chunk,
                                            small_pages=a.small_pages, progress=a.progress))
    elif ext == ".hwpx":
        from hwpx_parser import parse_hwpx
        doc = parse_hwpx(path, out_dir)
    elif ext == ".hwp":                         # HWP 5.0 바이너리를 직접 읽음 (LibreOffice 변환 안 함)
        from hwp_parser import parse_hwp
        doc = parse_hwp(path, out_dir)
    elif ext in (".docx", ".pptx"):
        from docling_flow import parse_with_docling
        doc = parse_with_docling(path, out_dir, kind=ext[1:])
    else:
        raise RuntimeError(f"지원하지 않는 형식: {ext}")
    if conversion:
        doc["source"].update(file=original.name, format=original.suffix.lower()[1:],
                             bytes=original.stat().st_size, sha256=file_sha256(original))
        doc["source"]["converted_with"] = dict(tool="libreoffice", perf=conversion)
    write_output(out_dir, doc)
    return doc, out_dir


def print_summary(doc, out_dir):
    s, st, p = doc["source"], doc["stats"], doc["perf"]
    pages = f"{s.get('pages')}쪽" if s.get("pages") else ""
    if s.get("page_mode") == "two_up":
        pages += f" (두 쪽 모아찍기 → 논리 {s['logical_pages']}쪽, 문서 쪽 번호 {s['logical_page_range']})"
    if s.get("pages_estimated"):
        pages = f"추정 {s['pages_estimated']}쪽 (문서에 저장된 줄 배치 정보 기준)"
    log(f"\n■ {s['file']}  [{s['format']}] {pages} {s.get('size_class', '')}")
    bt = st["by_type"]
    log("  요소: " + " | ".join(f"{k} {v}" for k, v in sorted(bt.items(), key=lambda x: -x[1])))
    log(f"  표 {st['tables']}개 (병합 칸 있어 재확인 필요 {len(doc['pending'].get('tables_to_refine', []))}) | "
        f"그림 {st['figures']}개 (이미지 저장 {st['figures_with_asset']}, 고유 자산 {len(doc['assets'])}) | "
        f"캡션 연결 {st['captions_linked']} | 제목 {len(doc['sections'])}개")
    if doc.get("skipped"):
        log("  제외: " + ", ".join(f"{k} {v}" for k, v in doc["skipped"].items() if v))
    pend = {k: len(v) for k, v in doc.get("pending", {}).items() if v}
    if pend:
        log("  이후 단계: " + ", ".join(f"{k} {v}" for k, v in pend.items()))
    t = p["total"]
    mem = (f" / 최대 메모리 {t['peak_rss_mb']}MB (이 파일 처리로 +{t['added_mb']}MB)" if "peak_rss_mb" in t else "")
    log(f"  실측: 경과 {t['wall_sec']}s / CPU {t['cpu_sec']}s{mem}")
    if "route_sec" in p:
        log(f"        단계: 사전훑기 {p['prepass']['wall_sec']}s · 쪽처리 {p['pages']['wall_sec']}s "
            f"(프로세스 {p['workers']}개) · 합치기 {p['merge']['wall_sec']}s | 경로별 합계: "
            + ", ".join(f"{k} {v}s" for k, v in p["route_sec"].items()))
    log(f"  결과: {out_dir}")


def main():
    ap = argparse.ArgumentParser(description="문서 파싱 1단계 → 공통 JSON")
    ap.add_argument("target", help="파일 또는 폴더")
    ap.add_argument("--out", default="parse_out")
    ap.add_argument("--engine", choices=["routed", "docling"], default="routed",
                    help="PDF 처리 방식: routed(쪽 분류 후 경로별, 기본) / docling(전체 Docling, 실험)")
    ap.add_argument("--ocr", action="store_true", help="스캔 쪽 OCR 실행 (rapidocr 필요)")
    ap.add_argument("--dpi", type=int, default=150, help="그림 렌더링 해상도")
    ap.add_argument("--workers", type=int, default=0, help="병렬 프로세스 수 (0=자동, CPU-1 최대 4)")
    ap.add_argument("--chunk", type=int, default=25, help="한 번에 처리할 쪽 수")
    ap.add_argument("--small-pages", type=int, default=80, help="이 쪽수 이하는 작은 문서(한 프로세스로 처리)")
    ap.add_argument("--progress", action="store_true")
    a = ap.parse_args()

    target = Path(a.target)
    files = sorted(p for p in target.iterdir() if p.suffix.lower() in SUPPORTED) if target.is_dir() else [target]
    if not files:
        sys.exit("지원하는 파일이 없습니다 (pdf, hwpx, docx, pptx, hwp, doc, ppt).")
    done = []
    for f in files:
        log(f"▶ {f.name}")
        try:
            doc, out_dir = parse_one(f, a)
        except Exception as e:
            import traceback
            log(f"  [실패] {type(e).__name__}: {e}")
            if a.progress:
                traceback.print_exc()
            continue
        print_summary(doc, out_dir)
        done.append(doc)
    if len(done) > 1:
        log("\n=== 전체 ===")
        log(f"{'파일':<34}{'형식':>6}{'쪽':>7}{'요소':>7}{'표':>5}{'그림':>5}{'경과(s)':>9}{'메모리MB':>9}")
        for d in done:
            s, st, t = d["source"], d["stats"], d["perf"]["total"]
            log(f"{s['file'][:33]:<34}{s['format']:>6}{str(s.get('pages') or s.get('pages_estimated') or '-'):>7}"
                f"{st['elements']:>7}{st['tables']:>5}{st['figures']:>5}{t['wall_sec']:>9}{t.get('peak_rss_mb', '-'):>9}")


if __name__ == "__main__":
    main()
