"""Decode only the physical page and the native table-call witness."""
import os
import re
from pathlib import Path


class TableHelperTimeout(TimeoutError):
    """The table helper exceeded its deadline on this one-based physical page."""


class TableFallbackFailed(RuntimeError):
    """Python recovery failed after a witnessed table SIGSEGV on this physical page."""


def table_crash_page(report: Path) -> int | None:
    pdf_module = Path(__file__).resolve().with_name("pdf_parser.py")
    frame = re.compile(rb'  File "' + re.escape(os.fsencode(pdf_module)) + rb'", line [0-9]+ in _native_find_tables')
    with report.open("rb") as stream:
        page = int.from_bytes(stream.read(4), "big")
        lines = stream.read(32768).splitlines()
    if not page or not lines or lines[0] != b"Fatal Python error: Segmentation fault":
        return None
    # Only frames from the faulting thread, never later threads or C-stack notes.
    frames = iter(lines[1:])
    header = next((line for line in frames if line), b"")
    if not (header.startswith((b"Stack (", b"Current thread ")) and b"most recent call first" in header):
        return None
    for line in frames:
        if not line.startswith(b'  File "'):
            break
        if frame.fullmatch(line):
            return page
    return None
