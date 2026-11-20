"""Parse one source into a private result directory beneath out."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


def parse_file(source: Path, out: Path) -> Path:
    """Return the vendor-format doc.json. Asset paths are relative to its parent."""
    source = Path(source).absolute()
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.lower() not in {
        ".txt", ".md", ".pdf", ".hwpx", ".hwp", ".docx", ".pptx", ".doc", ".ppt",
    }:
        raise ValueError(f"Unsupported document type: {source.suffix}")

    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    result = Path(tempfile.mkdtemp(prefix="parse-", dir=out))
    try:
        with tempfile.TemporaryDirectory(prefix="parser-work-") as work:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(source), str(result)],
                cwd=work,
                env={**os.environ, "TMPDIR": work, "TEMP": work, "TMP": work},
                capture_output=True,
            )
        document = result / source.name / "doc.json"
        if proc.returncode or not document.is_file():
            detail = proc.stderr[-2000:].decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Parsing {source.name} failed (exit {proc.returncode}): {detail}")
        return document
    except BaseException:
        shutil.rmtree(result)
        raise


def _worker(source: Path, result: Path) -> None:
    # The supplied modules use absolute sibling imports. Only the child sees these names.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ptssam_parser"))
    from common import ElementList, Meter, file_sha256, machine_info, stats_of, write_output
    from parse import parse_one

    kind = source.suffix.lower()[1:]
    if kind not in {"txt", "md"}:
        options = SimpleNamespace(out=result, engine="routed", dpi=150, ocr=False,
                                  workers=0, chunk=25, small_pages=80, progress=False)
        parse_one(source, options)
        return

    elements = ElementList()
    with Meter() as meter:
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
                    sha256=file_sha256(source), parser="text", engine="direct"),
        elements=elements.items, sections=elements.sections.sections, assets=[],
        skipped={}, pending={}, stats=stats_of(elements.items),
        perf=dict(total=meter.result()), machine=machine_info(),
    ))


if __name__ == "__main__":
    _worker(Path(sys.argv[1]), Path(sys.argv[2]))
