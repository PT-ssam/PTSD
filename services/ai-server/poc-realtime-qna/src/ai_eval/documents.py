"""Local source extraction with stable locators for AI evidence references.

Text-only extraction; scanned PDFs require OCR outside this adapter. DOCX table
cells are included in document order as paragraphs; images are not interpreted.

Locators (stable; evidence refs and the F02 source viewer depend on them):
  TXT/MD ``paragraph:N`` · PDF ``page:N`` · DOCX ``paragraph:N`` · PPTX ``slide:N``
  XLSX ``sheet:N`` · HWPX ``section:S:paragraph:N``; long units get ``:part:K``.
Legacy HWP (OLE binary) is not read: there is no maintained pure-Python reader,
so it is rejected with ``UnsupportedDocumentError`` and users are asked for HWPX/PDF.
"""
from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from .question_generation import EvidenceExcerpt

MAX_FILE_BYTES = 25 * 1024 * 1024          # legacy /api/lab/prepare limit
MAX_UPLOAD_BYTES = 400 * 1024 * 1024       # v11 proposal upload limit per file
MAX_DOCX_XML_BYTES = 50 * 1024 * 1024
MAX_ZIP_XML_BYTES = 200 * 1024 * 1024      # per XML part for XLSX/PPTX/HWPX (zip-bomb guard)
SOURCE_TYPES = frozenset({'RFP', 'PROPOSAL', 'EXPECTED_QA', 'PRESENTATION'})
SUPPORTED_EXTENSIONS = ('.pdf', '.docx', '.txt', '.md', '.xlsx', '.pptx', '.hwpx')
_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
_S = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
_R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
_PKG_REL = '{http://schemas.openxmlformats.org/package/2006/relationships}'


PARSER_VERSION = 'local-text-v2'   # bump when extraction/chunking changes: cached ingests are then re-parsed


class UnsupportedDocumentError(ValueError):
    """Extension the service cannot read; message is user-facing Korean (B06)."""


@dataclass(frozen=True)
class ParsedDocument:
    file_id: str
    source_type: str
    sha256: str
    parser_version: str
    excerpts: tuple[EvidenceExcerpt, ...]
    page_count: int | None = None


@dataclass(frozen=True)
class DocumentUnit:
    locator: str
    text: str
    section: str | None = None
    page_no: int | None = None


def check_supported_extension(filename: str) -> str:
    extension = Path(filename or '').suffix.lower()
    if extension == '.hwp':
        raise UnsupportedDocumentError('HWP 파일은 아직 읽을 수 없습니다. HWPX나 PDF로 저장해 다시 올려 주세요.')
    if extension not in SUPPORTED_EXTENSIONS:
        raise UnsupportedDocumentError('지원하지 않는 파일 형식입니다. PDF, DOCX, TXT, MD, XLSX, PPTX, HWPX 파일을 올려 주세요.')
    return extension


def _chunks(text: str, limit: int) -> list[str]:
    # Preserve exact text within each quote; locators include the part number.
    result = []
    for start in range(0, len(text), limit):
        part = text[start:start + limit].strip()
        if part:
            result.append(part)
    return result


def _local(tag) -> str:
    return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else ''


def _read_xml(archive: zipfile.ZipFile, name: str, limit: int = MAX_ZIP_XML_BYTES):
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError('document XML exceeds size limit')
    return ElementTree.fromstring(archive.read(info))


def _rels(archive: zipfile.ZipFile, part: str) -> dict[str, str]:
    """Relationship id -> archive path for an OOXML part."""
    path = PurePosixPath(part)
    rels_name = str(path.parent / '_rels' / (path.name + '.rels'))
    if rels_name not in archive.namelist():
        return {}
    result = {}
    for rel in _read_xml(archive, rels_name).iter(_PKG_REL + 'Relationship'):
        target = rel.get('Target', '')
        if rel.get('TargetMode') == 'External' or not target:
            continue
        resolved = target.lstrip('/') if target.startswith('/') else str(path.parent / target)
        parts: list[str] = []
        for piece in resolved.split('/'):
            if piece == '..':
                if parts: parts.pop()
            elif piece and piece != '.':
                parts.append(piece)
        result[rel.get('Id', '')] = '/'.join(parts)
    return result


def _nested_paragraphs(paragraph, p_name: str, t_name: str) -> list[str]:
    """Text of one paragraph, then paragraphs nested inside it (HWPX tables live inside runs)."""
    texts: list[str] = []
    nested: list = []

    def visit(node):
        for child in node:
            name = _local(child.tag)
            if name == t_name:
                texts.append(''.join(child.itertext()))
            elif name == p_name:
                nested.append(child)
            else:
                visit(child)

    visit(paragraph)
    result = [''.join(texts)]
    for child in nested:
        result.extend(_nested_paragraphs(child, p_name, t_name))
    return result


def _top_paragraphs(root, p_name: str, t_name: str) -> list[str]:
    result: list[str] = []

    def walk(node):
        for child in node:
            if _local(child.tag) == p_name:
                result.extend(_nested_paragraphs(child, p_name, t_name))
            else:
                walk(child)

    walk(root)
    return result


def _text_units(path: Path) -> list[DocumentUnit]:
    text = path.read_bytes().decode('utf-8-sig')
    units, section = [], None
    is_markdown = path.suffix.lower() == '.md'
    for index, block in enumerate(re.split(r'\n\s*\n', text), 1):
        if not block.strip():
            continue
        if is_markdown:
            heading = re.match(r'^\s*#{1,6}\s+(.+?)\s*#*\s*$', block.strip().splitlines()[0])
            if heading:
                section = heading.group(1).strip()
        units.append(DocumentUnit(f'paragraph:{index}', block, section))
    return units


def _pdf_units(path: Path) -> tuple[list[DocumentUnit], int]:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ValueError('encrypted PDF is not supported')
    units = [DocumentUnit(f'page:{i}', page.extract_text() or '', None, i) for i, page in enumerate(reader.pages, 1)]
    return units, len(reader.pages)


def _docx_units(path: Path) -> list[DocumentUnit]:
    with zipfile.ZipFile(path) as archive:
        root = _read_xml(archive, 'word/document.xml', MAX_DOCX_XML_BYTES)
    units, section = [], None
    for i, paragraph in enumerate(root.iter(_W + 'p'), 1):
        text = ''.join(node.text or '' for node in paragraph.iter(_W + 't'))
        if not text.strip():
            continue
        style = paragraph.find(f'{_W}pPr/{_W}pStyle')
        style_name = (style.get(_W + 'val') or '') if style is not None else ''
        if re.match(r'(?i)^(heading|title|제목)\s*\d*$', style_name) or re.match(r'(?i)^heading', style_name):
            section = text.strip()
        units.append(DocumentUnit(f'paragraph:{i}', text, section))
    return units


def _xlsx_units(path: Path) -> list[DocumentUnit]:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        shared: list[str] = []
        if 'xl/sharedStrings.xml' in names:
            for item in _read_xml(archive, 'xl/sharedStrings.xml').iter(_S + 'si'):
                shared.append(''.join(node.text or '' for node in item.iter(_S + 't')))
        workbook = _read_xml(archive, 'xl/workbook.xml')
        rels = _rels(archive, 'xl/workbook.xml')
        units = []
        for index, sheet in enumerate(workbook.iter(_S + 'sheet'), 1):
            target = rels.get(sheet.get(_R + 'id', ''))
            if not target or target not in names:
                continue
            rows = []
            for row in _read_xml(archive, target).iter(_S + 'row'):
                cells = []
                for cell in row.iter(_S + 'c'):
                    kind = cell.get('t')
                    if kind == 'inlineStr':
                        value = ''.join(node.text or '' for node in cell.iter(_S + 't'))
                    else:
                        raw = cell.find(_S + 'v')
                        value = raw.text if raw is not None and raw.text is not None else ''
                        if kind == 's' and value.strip().isdigit() and int(value) < len(shared):
                            value = shared[int(value)]
                    if value.strip():
                        cells.append(value.strip())
                if cells:
                    rows.append(' | '.join(cells))
            name = sheet.get('name') or f'시트 {index}'
            if rows:
                units.append(DocumentUnit(f'sheet:{index}', '\n'.join(rows), name))
    return units


def _pptx_units(path: Path) -> tuple[list[DocumentUnit], int]:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        presentation = _read_xml(archive, 'ppt/presentation.xml')
        rels = _rels(archive, 'ppt/presentation.xml')
        slide_parts = [rels.get(item.get(_R + 'id', '')) for item in presentation.iter(_P + 'sldId')]
        slide_parts = [part for part in slide_parts if part and part in names]
        units = []
        for number, part in enumerate(slide_parts, 1):
            root = _read_xml(archive, part)
            title = None
            for shape in root.iter(_P + 'sp'):
                placeholder = shape.find(f'{_P}nvSpPr/{_P}nvPr/{_P}ph')
                if placeholder is not None and placeholder.get('type') in {'title', 'ctrTitle'}:
                    title = ' '.join(''.join(t.text or '' for t in p.iter(_A + 't')) for p in shape.iter(_A + 'p')).strip() or None
                    break
            lines = [''.join(t.text or '' for t in p.iter(_A + 't')) for p in root.iter(_A + 'p')]
            text = '\n'.join(line for line in lines if line.strip())
            if text.strip():
                units.append(DocumentUnit(f'slide:{number}', text, title, number))
    return units, len(slide_parts)


def _hwpx_units(path: Path) -> list[DocumentUnit]:
    with zipfile.ZipFile(path) as archive:
        sections = sorted((name for name in archive.namelist() if re.fullmatch(r'Contents/section\d+\.xml', name)),
                          key=lambda name: int(re.search(r'(\d+)', name).group(1)))
        if not sections:
            raise ValueError('HWPX 본문(Contents/section*.xml)을 찾지 못했습니다.')
        units = []
        for s_index, name in enumerate(sections, 1):
            for p_index, text in enumerate(_top_paragraphs(_read_xml(archive, name), 'p', 't'), 1):
                if text.strip():
                    units.append(DocumentUnit(f'section:{s_index}:paragraph:{p_index}', text, None))
    return units


def extract_units(path: str | Path) -> tuple[list[DocumentUnit], int | None]:
    """Readable units in document order plus the page/slide count when the format has pages."""
    path = Path(path)
    extension = path.suffix.lower()
    if extension == '.hwp':
        check_supported_extension(path.name)
    try:
        if extension in {'.txt', '.md'}:
            return _text_units(path), None
        if extension == '.pdf':
            return _pdf_units(path)
        if extension == '.docx':
            return _docx_units(path), None
        if extension == '.xlsx':
            return _xlsx_units(path), None
        if extension == '.pptx':
            return _pptx_units(path)
        if extension == '.hwpx':
            return _hwpx_units(path), None
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ValueError(f'{extension[1:].upper()} 파일 구조를 읽지 못했습니다. 파일이 손상되었거나 다른 형식일 수 있습니다.') from exc
    raise ValueError('supported document types are PDF, DOCX, TXT, Markdown, XLSX, PPTX, and HWPX')


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def units_to_excerpts(units: list[DocumentUnit], *, file_id: str, source_type: str,
                      chunk_chars: int = 2000) -> list[EvidenceExcerpt]:
    excerpts = []
    for unit in units:
        chunks = _chunks(unit.text, chunk_chars)
        for part, quote in enumerate(chunks, 1):
            suffix = f':part:{part}' if len(chunks) > 1 else ''
            excerpts.append(EvidenceExcerpt(file_id, source_type, unit.locator + suffix, quote))
    return excerpts


def parse_document(path: str | Path, *, file_id: str, source_type: str, chunk_chars: int = 2000,
                   max_bytes: int = MAX_FILE_BYTES) -> ParsedDocument:
    path = Path(path)
    if not file_id.strip() or source_type not in SOURCE_TYPES:
        raise ValueError('file_id and a valid source_type are required')
    if not 100 <= chunk_chars <= 8000:
        raise ValueError('chunk_chars must be between 100 and 8000')
    if path.stat().st_size > max_bytes:
        raise ValueError(f'document exceeds {max_bytes // (1024 * 1024)} MiB')
    units, page_count = extract_units(path)
    excerpts = units_to_excerpts(units, file_id=file_id, source_type=source_type, chunk_chars=chunk_chars)
    if not excerpts:
        raise ValueError('no extractable text found; scanned documents may require OCR')
    return ParsedDocument(file_id, source_type, _sha256(path), PARSER_VERSION, tuple(excerpts), page_count)
