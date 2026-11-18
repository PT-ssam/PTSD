"""문서 → doc.json 요소(element) · 이미지 자산 · 검색 청크 변환 (BE 연동 문서 분석 작업용).

기존 ``documents.extract_units`` 의 텍스트 추출과 locator 규칙을 그대로 재사용하고, 그 위에
(1) 요소마다 안정적인 ``elementId``, (2) DOCX 표 · 제목 구분, (3) 이미지 추출을 더한다.

elementId 규칙 (같은 원본 파일 + 같은 PARSER_VERSION 이면 항상 같은 값):
  - 텍스트 요소의 elementId 는 기존 근거 locator 와 같다.
    TXT/MD ``paragraph:N`` · PDF ``page:N`` · DOCX ``paragraph:N`` · PPTX ``slide:N`` · XLSX ``sheet:N``
    · HWPX ``section:S:paragraph:N`` (N 은 원본 안의 구조적 순번이라 빈 문단이 빠져도 바뀌지 않는다)
  - DOCX 표는 ``table:T`` (문서 안 T번째 표). 표 안 문단은 따로 요소로 만들지 않고 표의 rows 에 담는다.
  - 이미지는 ``image:K`` (DOCX · HWPX), ``slide:N:image:K`` (PPTX), ``page:N:image:K`` (PDF).
  - 청크 id 는 ``{elementId}#{chunkIndex}`` 이고 fileId 와 함께 써야 전역에서 유일하다.

doc.json 안의 자산 경로는 항상 doc.json 기준 상대경로(``assets/<이름>``)다. S3 절대 키는 넣지 않는다.
"""
from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree

from .documents import (_A, _P, _R, _W, MAX_DOCX_XML_BYTES, _read_xml, _rels, check_supported_extension,
                        extract_units)

PARSER_VERSION = 'doc-elements-v1'
SCHEMA_VERSION = 'doc-json/v1'
CHUNK_CHARS = 2000
IMAGE_CONTENT_TYPES = {
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.bmp': 'image/bmp',
    '.tif': 'image/tiff', '.tiff': 'image/tiff', '.webp': 'image/webp', '.svg': 'image/svg+xml',
    '.emf': 'image/emf', '.wmf': 'image/wmf', '.jp2': 'image/jp2',
}
MAX_ASSET_BYTES = 50 * 1024 * 1024         # 이미지 한 장 상한(이보다 크면 건너뛰고 경고만 남긴다)
_DOCX_HEADING = re.compile(r'(?i)^(heading|title|제목)\s*\d*$|^heading')


@dataclass
class Asset:
    path: str                  # doc.json 기준 상대경로: assets/<이름>
    content_type: str
    data: bytes

    def meta(self) -> dict[str, Any]:
        return {'path': self.path, 'contentType': self.content_type, 'bytes': len(self.data),
                'sha256': hashlib.sha256(self.data).hexdigest()}


@dataclass
class ParsedFile:
    elements: list[dict[str, Any]]
    assets: list[Asset]
    page_count: int | None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Chunk:
    element_id: str
    chunk_index: int
    char_start: int
    char_end: int
    text: str


def _safe_asset_name(name: str, used: set[str]) -> str:
    stem = re.sub(r'[^A-Za-z0-9._-]+', '_', PurePosixPath(name).name).strip('._') or 'image'
    candidate, number = stem, 2
    while candidate.lower() in used:
        base, dot, ext = stem.rpartition('.')
        candidate = f'{base}_{number}.{ext}' if dot else f'{stem}_{number}'
        number += 1
    used.add(candidate.lower())
    return f'assets/{candidate}'


class _AssetBag:
    """같은 원본 이미지(part 이름)를 여러 번 참조해도 자산은 한 번만 올린다."""

    def __init__(self, warnings: list[str]):
        self.assets: list[Asset] = []
        self._by_source: dict[str, Asset] = {}
        self._used: set[str] = set()
        self._warnings = warnings

    def add(self, source_name: str, data: bytes) -> Asset | None:
        if source_name in self._by_source:
            return self._by_source[source_name]
        content_type = IMAGE_CONTENT_TYPES.get(PurePosixPath(source_name).suffix.lower())
        if content_type is None:
            return None
        if len(data) > MAX_ASSET_BYTES:
            self._warnings.append(f'이미지 {PurePosixPath(source_name).name} 이(가) 너무 커서 건너뛰었습니다.')
            return None
        asset = Asset(_safe_asset_name(source_name, self._used), content_type, data)
        self._by_source[source_name] = asset
        self.assets.append(asset)
        return asset


def _image_element(element_id: str, asset: Asset, *, section: str | None = None, page: int | None = None) -> dict:
    return {'elementId': element_id, 'type': 'image', 'text': '', 'section': section, 'page': page,
            'asset': asset.path}


def _text_type(extension: str, text: str) -> str:
    if extension == '.md' and re.match(r'^\s*#{1,6}\s+\S', text.strip().splitlines()[0] if text.strip() else ''):
        return 'heading'
    return {'.pdf': 'page', '.pptx': 'slide', '.xlsx': 'sheet'}.get(extension, 'paragraph')


def _docx_elements(path: Path, bag: _AssetBag) -> list[dict]:
    with zipfile.ZipFile(path) as archive:
        root = _read_xml(archive, 'word/document.xml', MAX_DOCX_XML_BYTES)
        rels = _rels(archive, 'word/document.xml')
        names = set(archive.namelist())
        # 기존 locator(paragraph:N)와 맞추려고 표 안 문단까지 포함한 문서 전체 순번을 먼저 매긴다.
        paragraph_no = {id(node): index for index, node in enumerate(root.iter(_W + 'p'), 1)}
        elements: list[dict] = []
        counters = {'table': 0, 'image': 0}
        section: str | None = None

        def images_in(node) -> list[dict]:
            found = []
            for blip in node.iter(_A + 'blip'):
                target = rels.get(blip.get(_R + 'embed', ''))
                if not target or target not in names:
                    continue
                asset = bag.add(target, archive.read(target))
                if asset is None:
                    continue
                counters['image'] += 1
                found.append(_image_element(f'image:{counters["image"]}', asset, section=section))
            return found

        def paragraph_text(node) -> str:
            return ''.join(text.text or '' for text in node.iter(_W + 't'))

        def visit(container):
            nonlocal section
            for child in container:
                tag = child.tag
                if tag == _W + 'p':
                    text = paragraph_text(child)
                    if text.strip():
                        style = child.find(f'{_W}pPr/{_W}pStyle')
                        style_name = (style.get(_W + 'val') or '') if style is not None else ''
                        kind = 'heading' if _DOCX_HEADING.match(style_name) else 'paragraph'
                        if kind == 'heading':
                            section = text.strip()
                        elements.append({'elementId': f'paragraph:{paragraph_no[id(child)]}', 'type': kind,
                                         'text': text, 'section': section, 'page': None})
                    elements.extend(images_in(child))
                elif tag == _W + 'tbl':
                    counters['table'] += 1
                    rows = []
                    for row in child.iter(_W + 'tr'):
                        cells = ['\n'.join(t for t in (paragraph_text(p) for p in cell.iter(_W + 'p')) if t.strip())
                                 for cell in row.findall(_W + 'tc')]
                        if any(cell.strip() for cell in cells):
                            rows.append(cells)
                    table_images = images_in(child)
                    if rows:
                        elements.append({'elementId': f'table:{counters["table"]}', 'type': 'table',
                                         'text': '\n'.join(' | '.join(cells) for cells in rows),
                                         'rows': rows, 'section': section, 'page': None})
                    elements.extend(table_images)
                elif tag in (_W + 'sectPr',):
                    continue
                else:
                    visit(child)   # w:sdt, w:sdtContent 등 감싸는 요소는 안으로 들어간다

        body = root.find(_W + 'body')
        visit(body if body is not None else root)
    return elements


def _pptx_slide_parts(archive: zipfile.ZipFile) -> list[str]:
    names = set(archive.namelist())
    presentation = _read_xml(archive, 'ppt/presentation.xml')
    rels = _rels(archive, 'ppt/presentation.xml')
    parts = [rels.get(item.get(_R + 'id', '')) for item in presentation.iter(_P + 'sldId')]
    return [part for part in parts if part and part in names]


def _pptx_images(path: Path, bag: _AssetBag, titles: dict[int, str | None]) -> dict[int, list[dict]]:
    by_slide: dict[int, list[dict]] = {}
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        for number, part in enumerate(_pptx_slide_parts(archive), 1):
            rels = _rels(archive, part)
            count = 0
            for blip in _read_xml(archive, part).iter(_A + 'blip'):
                target = rels.get(blip.get(_R + 'embed', ''))
                if not target or target not in names:
                    continue
                asset = bag.add(target, archive.read(target))
                if asset is None:
                    continue
                count += 1
                by_slide.setdefault(number, []).append(
                    _image_element(f'slide:{number}:image:{count}', asset, section=titles.get(number), page=number))
    return by_slide


def _pdf_images(path: Path, bag: _AssetBag, warnings: list[str]) -> dict[int, list[dict]]:
    by_page: dict[int, list[dict]] = {}
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        for number, page in enumerate(reader.pages, 1):
            try:
                images = list(page.images)
            except Exception:       # 이미지 디코딩 실패는 텍스트 분석을 막지 않는다
                warnings.append(f'{number}쪽 이미지를 꺼내지 못했습니다.')
                continue
            count = 0
            for image in images:
                name = f'page-{number}-{PurePosixPath(image.name).name}'
                if not PurePosixPath(name).suffix:
                    name += '.png'
                asset = bag.add(name, image.data)
                if asset is None:
                    continue
                count += 1
                by_page.setdefault(number, []).append(
                    _image_element(f'page:{number}:image:{count}', asset, page=number))
    except Exception:
        warnings.append('PDF 이미지를 꺼내지 못했습니다.')
    return by_page


def _hwpx_images(path: Path, bag: _AssetBag) -> list[dict]:
    # HWPX 는 본문 안 그림 위치를 아직 해석하지 않는다. BinData 의 그림을 문서 끝에 순서대로 붙인다.
    elements = []
    with zipfile.ZipFile(path) as archive:
        for name in sorted(n for n in archive.namelist() if n.startswith('BinData/')):
            asset = bag.add(name, archive.read(name))
            if asset is not None:
                elements.append(_image_element(f'image:{len(elements) + 1}', asset))
    return elements


def parse_file(path: str | Path) -> ParsedFile:
    """원본 파일 하나를 doc.json 요소 목록과 이미지 자산으로 바꾼다. 실패하면 ValueError(한국어 메시지)."""
    path = Path(path)
    extension = check_supported_extension(path.name)
    warnings: list[str] = []
    bag = _AssetBag(warnings)
    if extension == '.docx':
        try:
            elements = _docx_elements(path, bag)
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
            raise ValueError('DOCX 파일 구조를 읽지 못했습니다. 파일이 손상되었거나 다른 형식일 수 있습니다.') from exc
        page_count = None
    else:
        units, page_count = extract_units(path)
        elements = []
        images: dict[int, list[dict]] = {}
        if extension == '.pptx':
            images = _pptx_images(path, bag, {unit.page_no: unit.section for unit in units})
        elif extension == '.pdf':
            images = _pdf_images(path, bag, warnings)
        placed: set[int] = set()
        for unit in units:
            if unit.text.strip():
                elements.append({'elementId': unit.locator, 'type': _text_type(extension, unit.text),
                                 'text': unit.text, 'section': unit.section, 'page': unit.page_no})
            if unit.page_no in images:
                elements.extend(images[unit.page_no])
                placed.add(unit.page_no)
        for number in sorted(set(images) - placed):      # 글자가 없는 쪽/슬라이드의 그림
            elements.extend(images[number])
        if extension == '.hwpx':
            elements.extend(_hwpx_images(path, bag))
    for order, element in enumerate(elements, 1):
        element['order'] = order
    if not any(element['text'].strip() for element in elements):
        raise ValueError('no extractable text found; scanned documents may require OCR')
    return ParsedFile(elements, bag.assets, page_count, warnings)


def build_doc_json(parsed: ParsedFile, *, project_id: str, file_id: str, file_type: str, storage_key: str,
                   sha256: str, size_bytes: int) -> dict[str, Any]:
    return {
        'schemaVersion': SCHEMA_VERSION,
        'parserVersion': PARSER_VERSION,
        'projectId': project_id,
        'fileId': file_id,
        'fileType': file_type,
        'source': {'storageKey': storage_key, 'extension': Path(storage_key).suffix.lower().lstrip('.'),
                   'sha256': sha256, 'sizeBytes': size_bytes},
        'pageCount': parsed.page_count,
        'elementCount': len(parsed.elements),
        'elements': parsed.elements,
        'assets': [asset.meta() for asset in parsed.assets],
        'warnings': parsed.warnings,
    }


def chunk_elements(elements: list[dict], chunk_chars: int = CHUNK_CHARS) -> list[Chunk]:
    """검색 청크. 긴 요소는 chunk_chars 단위로 자르고 요소 안 글자 위치(charStart/charEnd)를 남긴다."""
    chunks = []
    for element in elements:
        text = element.get('text') or ''
        index = 0
        for start in range(0, len(text), chunk_chars):
            raw = text[start:start + chunk_chars]
            stripped = raw.strip()
            if not stripped:
                continue
            offset = start + (len(raw) - len(raw.lstrip()))
            chunks.append(Chunk(element['elementId'], index, offset, offset + len(stripped), stripped))
            index += 1
    return chunks
