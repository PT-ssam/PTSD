"""Parse one source into a private result directory beneath out."""
from __future__ import annotations

import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace


TIMEOUT_EXIT = 124
TABLE_TIMEOUT_EXIT = 120
TABLE_FALLBACK_EXIT = 121


class ParserTimeoutError(TimeoutError):
    """The file exceeded its parser execution deadline."""


class PdfTableHelperTimeout(ParserTimeoutError):
    def __init__(self, page: int):
        self.page = page
        super().__init__("PDF table helper timed out")


class PdfTableDetectionCrash(RuntimeError):
    def __init__(self, pages: tuple[int, ...], *, fallback_failed=False):
        self.pages = pages
        self.fallback_failed = fallback_failed
        super().__init__("PDF table detection terminated with SIGSEGV")


def _table_crash_pages(directory: Path) -> tuple[int, ...]:
    from ..ptssam_parser.pdf_faults import table_crash_page
    return tuple(sorted({page for report in directory.glob("*.fault") if (page := table_crash_page(report))}))


def parser_timeout_seconds() -> int:
    seconds = int(os.environ.get("FILE_PARSING_TIMEOUT_SECONDS", "3600"))
    if seconds < 1 or seconds > 86400:
        raise ValueError("FILE_PARSING_TIMEOUT_SECONDS must be between 1 and 86400")
    return seconds


def parse_file(source: Path, out: Path, *, consume_source: bool = False, lock_fd: int | None = None) -> Path:
    """Return the vendor-format doc.json. Asset paths are relative to its parent."""
    source = Path(source).absolute()
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.lower() not in {
        ".txt", ".md", ".pdf", ".hwpx", ".hwp", ".docx", ".pptx", ".doc", ".ppt", ".xlsx",
    }:
        raise ValueError(f"Unsupported document type: {source.suffix}")

    timeout = parser_timeout_seconds()
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    result = Path(tempfile.mkdtemp(prefix="parse-", dir=out))
    try:
        is_pdf = source.suffix.lower() == ".pdf"
        with (
            tempfile.TemporaryDirectory(prefix="fault-", dir=result) as faults,
            tempfile.TemporaryFile() as errors,
            subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "supervise",
                 str(os.getpid()), str(timeout), str(source), str(result), str(int(consume_source))],
                # 같은 flock을 감시자 종료까지 유지한다. 파서 자식에게는 전달하지 않는다.
                env={**os.environ, "PTSSAM_PDF_FAULT_DIR": faults if is_pdf else ""},
                pass_fds=() if lock_fd is None else (lock_fd,),
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True,
            ) as supervisor,
        ):
            try:
                code = supervisor.wait()
            finally:
                # 호출 취소와 워커 사망 모두 stdin의 EOF로 전달한다. 감시자가 그룹을 정리할 때까지 기다린다.
                supervisor.stdin.close()
                supervisor.wait()
            if code == TIMEOUT_EXIT:
                raise ParserTimeoutError("File parser or Office conversion timed out")
            if is_pdf and code in (TABLE_TIMEOUT_EXIT, TABLE_FALLBACK_EXIT):
                data = (Path(faults) / "terminal-page").read_bytes()
                page = int.from_bytes(data, "big")
                if len(data) != 4 or page == 0:
                    raise RuntimeError("Invalid PDF terminal page")
                if code == TABLE_TIMEOUT_EXIT:
                    raise PdfTableHelperTimeout(page)
                raise PdfTableDetectionCrash((page,), fallback_failed=True)
            document = result / source.name / "doc.json"
            if code or not document.is_file():
                if is_pdf:
                    pages = _table_crash_pages(Path(faults)) if code else ()
                    if pages:
                        raise PdfTableDetectionCrash(pages)
                    raise RuntimeError(f"PDF parser failed (exit {code})")
                errors.seek(max(0, errors.seek(0, os.SEEK_END) - 2000))
                detail = errors.read().decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"Parsing {source.name} failed (exit {code}): {detail}")
        return document
    except BaseException:
        shutil.rmtree(result)
        raise


def _supervise(owner: int, timeout: int, source: Path, result: Path, consume_source: bool) -> int:
    deadline = time.monotonic() + timeout
    try:
        with tempfile.TemporaryDirectory(prefix="parser-work-") as work:
            if os.getppid() != owner:
                return 1
            read_fd, write_fd = os.pipe()
            with os.fdopen(read_fd, "rb", buffering=0) as done, os.fdopen(write_fd, "wb") as sender:
                with subprocess.Popen(
                    [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "parse",
                     str(source), str(result), str(write_fd)],
                    cwd=work, env={**os.environ, "TMPDIR": work, "TEMP": work, "TMP": work},
                    stdin=subprocess.DEVNULL, pass_fds=(write_fd,), start_new_session=True,
                ) as parser:
                    sender.close()
                    try:
                        while os.getppid() == owner:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                return TIMEOUT_EXIT
                            ready, _, _ = select.select([sys.stdin.buffer, done], [], [], min(0.25, remaining))
                            if sys.stdin.buffer in ready:
                                return 1
                            if done in ready:
                                status = done.read(1)
                                if status:
                                    return status[0]
                                # 결과 없이 끝남: 시그널로 죽었으면(메모리 초과 9, 라이브러리 오류 11 등) 이유를 남긴다
                                try:
                                    parser.wait(timeout=5)
                                except subprocess.TimeoutExpired:
                                    pass
                                if parser.returncode is not None and parser.returncode < 0:
                                    print(f"parser killed by signal {-parser.returncode}", file=sys.stderr, flush=True)
                                return 1
                        return 1
                    finally:
                        # 완료 코드는 파이프로 받는다. 리더 PID는 그룹 종료 이후 Popen이 회수한다.
                        try:
                            os.killpg(parser.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
    finally:
        if consume_source:
            source.unlink(missing_ok=True)
        if os.getppid() != owner:
            shutil.rmtree(result, ignore_errors=True)


def _worker(source: Path, result: Path) -> None:
    from common import ElementList, Meter, file_sha256, machine_info, stats_of, write_output
    from parse import parse_one

    kind = source.suffix.lower()[1:]
    if kind not in {"txt", "md", "xlsx"}:
        options = SimpleNamespace(out=result, engine="routed", dpi=150, ocr=False,
                                  workers=0, chunk=25, small_pages=80, progress=False)
        parse_one(source, options)
        if kind == "pdf" and os.environ.get("FILE_TABLE_VISION", "on").strip().lower() not in {"0", "false", "off", "no"}:
            # 표 다시 읽기용 표 영역 이미지·글자층. 신뢰할 수 없는 PDF 렌더링이라 격리된 파서 안에서 만든다.
            # 실패해도 파싱 결과는 그대로 쓴다(표 다시 읽기만 건너뜀).
            try:
                from table_crops import render_table_crops
                render_table_crops(source, result / source.name)
            except Exception as exc:
                print(f"table crops skipped: {type(exc).__name__}", file=sys.stderr)
        return

    elements = ElementList()
    with Meter() as meter:
        if kind == "xlsx":
            from xlsx_parser import add_workbook_rows
            add_workbook_rows(source, elements)
        else:
            with source.open(encoding="utf-8-sig") as stream:
                for line_number, line in enumerate(stream, 1):
                    line = line.rstrip("\r\n")
                    if not line.strip():
                        continue
                    loc = {"line": line_number}
                    heading = re.match(r"^ {0,3}(#{1,6})\s+(.+)$", line) if kind == "md" else None
                    if heading:
                        elements.add_heading(len(heading[1]), heading[2], loc)
                    else:
                        elements.add("paragraph", line, loc)
    write_output(result / source.name, dict(
        source=dict(file=source.name, format=kind, bytes=source.stat().st_size,
                    sha256=file_sha256(source), parser="openpyxl" if kind == "xlsx" else "text", engine="direct"),
        elements=elements.items, sections=elements.sections.sections, assets=[],
        skipped={}, pending={}, stats=stats_of(elements.items),
        perf=dict(total=meter.result()), machine=machine_info(),
    ))


if __name__ == "__main__":
    if sys.argv[1] == "supervise":
        sys.exit(_supervise(int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]), bool(int(sys.argv[6]))))
    if sys.argv[1] != "parse":
        sys.exit(2)
    # The vendor modules use absolute sibling imports. Only the child sees them.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ptssam_parser"))
    from pdf_faults import TableFallbackFailed, TableHelperTimeout
    source = Path(sys.argv[2])
    result_fd = int(sys.argv[4])
    os.set_inheritable(result_fd, False)
    try:
        _worker(source, Path(sys.argv[3]))
    except (TableFallbackFailed, TableHelperTimeout) as exc:
        page, = exc.args
        (Path(os.environ["PTSSAM_PDF_FAULT_DIR"]) / "terminal-page").write_bytes(page.to_bytes(4, "big"))
        status = TABLE_TIMEOUT_EXIT if isinstance(exc, TableHelperTimeout) else TABLE_FALLBACK_EXIT
    except subprocess.TimeoutExpired:
        status = TIMEOUT_EXIT
    except Exception:
        if source.suffix.lower() != ".pdf":
            raise
        # Signal before interpreter shutdown can wait for an unrelated pool worker.
        status = 1
    else:
        status = 0
    os.write(result_fd, bytes([status]))
