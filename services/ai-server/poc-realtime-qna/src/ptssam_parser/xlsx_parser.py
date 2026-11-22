"""Extract bounded worksheet excerpts with their original Excel coordinates."""
from datetime import date, time, timedelta
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.worksheet.formula import DataTableFormula


MAX_UNPACKED_BYTES = 64 * 1024 * 1024
MAX_CELLS = 100_000
MAX_TEXT_BYTES = 8 * 1024 * 1024
# Keep each excerpt inside the file embedder's 2,000-character text window.
MAX_EXCERPT = 2000


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, DataTableFormula):
        fields = " ".join(f"{key}={item}" for key, item in value if key != "t")
        return f"[dataTable {fields}]"
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool, timedelta)):
        return str(value)
    return getattr(value, "text", "") or ""


def row_excerpts(cells):
    parts = []
    size = 0
    first = last = None
    for coord, value in cells:
        prefix = f"{coord}: "
        width = MAX_EXCERPT - len(prefix)
        for start in range(0, len(value), width):
            part = prefix + value[start:start + width]
            if parts and size + 3 + len(part) > MAX_EXCERPT:
                yield first, last, " | ".join(parts)
                parts = []
                size = 0
            if not parts:
                first = coord
            else:
                size += 3
            last = coord
            parts.append(part)
            size += len(part)
    if parts:
        yield first, last, " | ".join(parts)


def add_workbook_rows(source, elements):
    # openpyxl loads shared strings and styles even in read-only mode.
    with ZipFile(source) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_UNPACKED_BYTES:
            raise ValueError("XLSX uncompressed size limit exceeded")
    book = load_workbook(source, read_only=True, data_only=False, keep_links=False)
    count = text_bytes = 0
    def row_cells(row):
        nonlocal count
        for cell in row:
            value = cell_text(cell.value)
            if value.strip():
                count += 1
                if count > MAX_CELLS:
                    raise ValueError("XLSX extracted cell limit exceeded")
                yield cell.coordinate, value

    def charge(text):
        nonlocal text_bytes
        text_bytes += len(text.encode("utf-8"))
        if text_bytes > MAX_TEXT_BYTES:
            raise ValueError("XLSX extracted text limit exceeded")

    try:
        for sheet in book.worksheets:
            sheet.reset_dimensions()
            heading_added = False
            for number, row in enumerate(sheet.iter_rows(), start=1):
                for first, last, excerpt in row_excerpts(row_cells(row)):
                    if not heading_added:
                        charge(sheet.title)
                        elements.add_heading(1, sheet.title, {"sheet": sheet.title})
                        heading_added = True
                    charge(excerpt)
                    loc = {"sheet": sheet.title, "row": number,
                           "cellRange": first if first == last else f"{first}:{last}"}
                    elements.add("paragraph", excerpt, loc)
    finally:
        book.close()
