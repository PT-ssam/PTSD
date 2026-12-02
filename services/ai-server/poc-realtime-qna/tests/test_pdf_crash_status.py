"""A fatal-stack witness is required. A stale page, ordinary exception or timeout is insufficient."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from contextlib import nullcontext
from unittest.mock import patch

import pytest

from src.file_jobs import parser

VENDOR = Path(parser.__file__).resolve().parents[1] / "ptssam_parser"


@pytest.mark.parametrize("during,expected", [(True, (7,)), (False, ())])
def test_faulting_thread_and_physical_page(tmp_path, during, expected):
    pytest.importorskip("pymupdf")
    pytest.importorskip("psutil")
    # Synthetic signal in a disposable interpreter. No malformed input or project data.
    script = """
import os, resource, signal, sys
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
sys.path.insert(0, sys.argv[1])
import pdf_parser
class Page:
    number = 6
    def find_tables(self):
        if sys.argv[2] == 'during':
            os.kill(os.getpid(), signal.SIGSEGV)
        return type('Result', (), {'tables': []})()
pdf_parser._find_tables(Page())
os.kill(os.getpid(), signal.SIGSEGV)
"""
    proc = subprocess.run([sys.executable, "-I", "-c", script, str(VENDOR), "during" if during else "after"],
                          cwd=tmp_path, capture_output=True, env={**os.environ, "PTSSAM_PDF_FAULT_DIR": str(tmp_path)})
    assert proc.returncode == -signal.SIGSEGV
    assert parser._table_crash_pages(tmp_path) == expected


def test_report_from_another_thread_is_not_evidence(tmp_path):
    (tmp_path / "1.fault").write_bytes((7).to_bytes(4, "big") + (
        'Fatal Python error: Segmentation fault\n\nCurrent thread 0x1 (most recent call first):\n'
        '  File "unrelated.py", line 1 in unrelated\n\nThread 0x2 (most recent call first):\n'
        f'  File "{VENDOR}/pdf_parser.py", line 1 in _native_find_tables\n').encode())
    assert parser._table_crash_pages(tmp_path) == ()


@pytest.mark.parametrize("failure,code", [
    (parser.PdfTableDetectionCrash((7,)), "PDF_TABLE_DETECTION_CRASH"),
    (RuntimeError("PDF parser failed (exit 1)"), "DOCUMENT_PARSE_FAILED"),
    (parser.ParserTimeoutError(), "DOCUMENT_PARSE_TIMEOUT"),
])
def test_worker_terminal_status(tmp_path, monkeypatch, failure, code):
    monkeypatch.setenv("FILE_JOBS_REDIS_URL", "redis://localhost:6379")
    from src.file_jobs import worker
    row = {"kind": worker.PARSE, "job_id": "test", "execution_attempts": 1, "request": "{}"}
    with patch.object(worker, "job_directory", return_value=nullcontext((tmp_path, None))), \
            patch.object(worker, "process", side_effect=failure):
        result, delay = worker.process_file(row)
    assert (result["status"], result["error_code"], result["callback"], delay) == ("FAILED", code, "PENDING", 0)


def test_real_searchable_pdf_through_supervisor(tmp_path):
    fitz = pytest.importorskip("pymupdf")
    pytest.importorskip("psutil")
    source = tmp_path / "source.pdf"
    with fitz.open() as document:
        page = document.new_page()
        for i in range(3):
            page.draw_line((50, 50 + i * 40), (250, 50 + i * 40))
            page.draw_line((50 + i * 100, 50), (50 + i * 100, 130))
        for x, y, text in [(60, 72, 'North'), (160, 72, 'South'), (60, 112, 'West'), (160, 112, 'East')]:
            page.insert_text((x, y), text)
        document.new_page().insert_text((50, 80), 'Other page evidence.')
        document.save(source)
    path = parser.parse_file(source, tmp_path / "out")
    elements = json.loads(path.read_bytes())["elements"]
    assert any(e["type"] == "table" and "North" in e["text"] for e in elements)
    assert any(e["loc"]["page"] == 2 and "Other page evidence" in e["text"] for e in elements)
    assert not list(path.parents[1].rglob("*.fault"))


@pytest.mark.parametrize(("exit_code", "failure"), [(1, parser.PdfTableDetectionCrash),
                                                     (parser.TIMEOUT_EXIT, parser.ParserTimeoutError)])
def test_supervisor_failure_handoff(tmp_path, monkeypatch, exit_code, failure):
    from unittest.mock import MagicMock
    source = tmp_path / "source.pdf"
    source.touch()

    def launch(*args, env, **kwargs):
        report = Path(env["PTSSAM_PDF_FAULT_DIR"]) / "1.fault"
        report.write_bytes((3).to_bytes(4, "big") + (
            'Fatal Python error: Segmentation fault\n\nStack (most recent call first):\n'
            f'  File "{VENDOR}/pdf_parser.py", line 1 in _native_find_tables\n').encode())
        child = MagicMock()
        child.wait.return_value = exit_code
        return nullcontext(child)

    monkeypatch.setattr(parser.subprocess, "Popen", launch)
    with pytest.raises(failure) as caught:
        parser.parse_file(source, tmp_path / "out")
    if isinstance(caught.value, parser.PdfTableDetectionCrash):
        assert caught.value.pages == (3,)
    assert list((tmp_path / "out").iterdir()) == []


def _inject_table_signal(path, directory, channel, *, failures, trace):
    """Model a dying detector without relying on a particular PDF or PyMuPDF build."""
    import resource
    import pdf_parser
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def detect(page, **kwargs):
        assert kwargs == {}
        assert page.parent.name == path
        with open(trace, 'a') as stream:
            print(page.number + 1, file=stream)
        if page.number + 1 in failures:
            os.kill(os.getpid(), signal.SIGSEGV)
        return type("Finder", (), {"tables": []})()

    with patch.object(pdf_parser.pymupdf.Page, "find_tables", detect):
        pdf_parser._table_server(path, directory, channel)


@pytest.mark.parametrize("failures", [{2, 4}, {1, 2, 3, 4}])
def test_only_faulting_pages_retry_once_on_original_document(tmp_path, monkeypatch, failures):
    from functools import partial
    monkeypatch.syspath_prepend(str(VENDOR))
    pdf = pytest.importorskip("pdf_parser")
    source = tmp_path / "original.pdf"
    with pdf.pymupdf.open() as doc:
        for _ in range(4):
            doc.new_page()
        doc.save(source)
    trace = tmp_path / "calls"
    monkeypatch.setattr(pdf, "_FAULT_DIR", str(tmp_path))
    monkeypatch.setattr(pdf, "_table_server", partial(_inject_table_signal, failures=failures, trace=trace))
    retried = []

    def fallback(page, **kwargs):
        assert page.parent.name == str(source) and kwargs == {"use_layout": False}
        retried.append(page.number + 1)
        return type("Finder", (), {"tables": []})()

    # Bind diagnostics only in the disposable detector children. The parent is pytest here.
    monkeypatch.setattr(pdf, "_record_table_page", lambda _: None)
    with pdf.pymupdf.open(source) as doc, patch.object(pdf.pymupdf.Page, "find_tables", fallback), \
            pdf._isolated_table_reader(str(source)) as read:
        for page in doc:
            tables, counts, recovered = read(page, [tuple(page.rect)])
            assert (tables, counts, recovered) == ([], {}, page.number + 1 in failures)
    assert retried == sorted(failures)
    assert trace.read_text().splitlines() == ["1", "2", "3", "4"]
    assert not list(tmp_path.rglob("*.fault"))


def _exit_outside_detector(path, directory, channel):
    channel.recv_bytes()
    os._exit(7)


def test_unconfirmed_child_loss_does_not_recover(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(VENDOR))
    pdf = pytest.importorskip("pdf_parser")
    monkeypatch.setattr(pdf, "_FAULT_DIR", str(tmp_path))
    monkeypatch.setattr(pdf, "_table_server", _exit_outside_detector)
    with patch.object(pdf, "_page_tables") as fallback, pdf._isolated_table_reader("unused") as read:
        with pytest.raises(RuntimeError, match="without a matching fault witness"):
            read(type("Page", (), {"number": 1})(), [])
        fallback.assert_not_called()


def test_recovery_extraction_error_cannot_be_reported_as_empty_tables(monkeypatch):
    monkeypatch.syspath_prepend(str(VENDOR))
    pdf = pytest.importorskip("pdf_parser")
    with patch.object(pdf, "_find_tables", side_effect=ValueError("unreadable")):
        with pytest.raises(ValueError, match="unreadable"):
            pdf._page_tables(None, [], layout_off=True)


def test_two_up_recovery_uses_layout_off_for_both_original_clips(monkeypatch):
    monkeypatch.syspath_prepend(str(VENDOR))
    pdf = pytest.importorskip("pdf_parser")
    with pdf.pymupdf.open() as doc:
        page = doc.new_page(width=200, height=100)
        original = tuple(page.cropbox)
        left, right = (0, 0, 100, 100), (100, 0, 200, 100)
        seen = []

        def tables(current, layout_off):
            assert current is page and layout_off
            seen.append(tuple(current.cropbox))
            return [{"bbox": (0, 0, current.cropbox.width, 10)}]

        with patch.object(pdf, "_find_tables", tables):
            result, counts = pdf._page_tables(page, [left, right], layout_off=True)
        assert seen == [original, left, right]
        assert [t["bbox"] for t in result] == [(0, 0, 100, 10), (100, 0, 200, 10)]
        assert counts == {"two_up_table_resplit": 1}
        assert tuple(page.cropbox) == original


@pytest.mark.parametrize("mode,expected_code", [
    ("partial_reply", "DOCUMENT_PARSE_TIMEOUT"),
    ("fallback_error", "PDF_TABLE_DETECTION_CRASH"),
])
def test_nested_chunk_failure_reaches_worker_before_stuck_sibling(tmp_path, monkeypatch, caplog, mode, expected_code):
    """Exercise the actual supervisor, two spawned chunks, and their nested table helpers."""
    import shutil
    import time
    fitz = pytest.importorskip("pymupdf")
    psutil = pytest.importorskip("psutil")
    monkeypatch.setenv("FILE_JOBS_REDIS_URL", "redis://localhost:6379")
    from src.file_jobs import worker

    # Instrument a private copy so -I and spawn use real parser entry points,
    # while all synthetic fault behavior stays outside the production modules.
    vendor = tmp_path / "src" / "ptssam_parser"
    shutil.copytree(VENDOR, vendor, ignore=shutil.ignore_patterns("__pycache__"))
    driver = vendor.parent / "file_jobs" / "parser.py"
    driver.parent.mkdir()
    shutil.copyfile(parser.__file__, driver)
    monkeypatch.setattr(parser, "__file__", str(driver))
    with (vendor / "pdf_parser.py").open("a") as stream:
        stream.write("""
_real_work_chunk = work_chunk
_real_table_server = _table_server

def work_chunk(job):
    os.environ["FILE_PARSING_TABLE_TIMEOUT_SECONDS"] = "60" if job[1][0] == 0 else "2"
    return _real_work_chunk(job)

def _table_server(path, directory, channel):
    import resource, struct
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    root = Path(path).parent

    def detect(page, **options):
        number = page.number + 1
        (root / f"helper-{number}").write_text(f"{os.getpid()} {os.getppid()}")
        if number == 1:
            time.sleep(60)
        if number == 26:
            # Ensure the earlier chunk actually has a live nested helper.
            while not (root / "helper-1").exists():
                time.sleep(0.01)
            if os.environ["PDF_TEST_MODE"] == "partial_reply":
                # A readable length header and an incomplete payload must still time out.
                os.write(channel.fileno(), struct.pack("!i", 20) + b"x")
                time.sleep(60)
            os.kill(os.getpid(), signal.SIGSEGV)
        raise AssertionError("unexpected page")

    pymupdf.Page.find_tables = detect
    return _real_table_server(path, directory, channel)

_original_page_tables = _page_tables
def _page_tables(page, clips, layout_off=False):
    if layout_off:
        raise ValueError("PRIVATE_DOCUMENT_CONTENT")
    return _original_page_tables(page, clips, layout_off)
""")
    monkeypatch.setenv("PTSSAM_PDF_WORKERS", "2")
    monkeypatch.setenv("FILE_PARSING_TIMEOUT_SECONDS", "25")
    monkeypatch.setenv("PDF_TEST_MODE", mode)
    source = tmp_path / "source.pdf"
    with fitz.open() as document:
        for number in range(1, 82):
            page = document.new_page()
            if number in (1, 26):
                for i in range(3):
                    page.draw_line((30, 30 + 30 * i), (90, 30 + 30 * i))
                    page.draw_line((30 + 30 * i, 30), (30 + 30 * i, 90))
        document.save(source)

    row = {"kind": worker.PARSE, "job_id": "nested-test", "execution_attempts": 1, "request": "{}"}
    start = time.monotonic()
    with patch.object(worker, "job_directory", return_value=nullcontext((tmp_path, None))), \
            patch.object(worker, "process", side_effect=lambda *a, **kw: parser.parse_file(source, tmp_path / "out")):
        result, delay = worker.process_file(row)
    assert time.monotonic() - start < 15
    assert (result["status"], result["error_code"], delay) == ("FAILED", expected_code, 0)
    assert ("physicalPage=26" if mode == "partial_reply" else "physicalPages=(26,)") in caplog.text
    if mode == "fallback_error":
        assert "fallbackFailed=True" in caplog.text
    assert "PRIVATE_DOCUMENT_CONTENT" not in caplog.text
    assert not list((tmp_path / "out").iterdir())
    pids = {int(pid) for n in (1, 26) for pid in (tmp_path / f"helper-{n}").read_text().split()}
    def running(pid):
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
    deadline = time.monotonic() + 2
    while any(running(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not any(running(pid) for pid in pids)
