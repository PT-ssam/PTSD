"""Image extraction from uploaded documents (PDF · PPTX · DOCX · HWPX) for the image-summary step.

Text parsing (documents.py) stays text-only. This module only *pulls the embedded images out* so the analysis can
summarise them with a vision model and index the summary next to the text (see image_summary.py). Nothing here
calls a model.

Locators follow the text locators so evidence links still point at the right place:
  PDF  page:<n>:image:<k>     PPTX  slide:<n>:image:<k>     DOCX/HWPX  image:<k>

Small images (icons, bullets, logos) are skipped by byte size and pixel size; the number of images per file is
capped (PTSSAM_IMAGE_MAX_PER_FILE, default 30). Duplicates (same bytes repeated on every page, e.g. a header logo)
are kept once.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

logger = logging.getLogger('ptssam.media')

DEFAULT_MAX_PER_FILE = 30
MIN_IMAGE_BYTES = 12_000
MIN_IMAGE_SIDE = 160
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MIME_BY_EXT = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif',
               '.webp': 'image/webp', '.bmp': 'image/bmp'}
SUPPORTED_MIME = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}


@dataclass(frozen=True)
class ExtractedImage:
    locator: str
    page_no: int | None
    mime: str
    data: bytes
    width: int | None = None
    height: int | None = None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def max_images_per_file() -> int:
    try:
        value = int(os.environ.get('PTSSAM_IMAGE_MAX_PER_FILE', '').strip() or DEFAULT_MAX_PER_FILE)
    except ValueError:
        return DEFAULT_MAX_PER_FILE
    return value if 0 <= value <= 200 else DEFAULT_MAX_PER_FILE


def image_size(data: bytes) -> tuple[int | None, int | None]:
    """(width, height) from the PNG / JPEG / GIF header; (None, None) when unknown."""
    try:
        if data[:8] == b'\x89PNG\r\n\x1a\n':
            return struct.unpack('>II', data[16:24])
        if data[:6] in (b'GIF87a', b'GIF89a'):
            return struct.unpack('<HH', data[6:10])
        if data[:2] == b'\xff\xd8':
            index = 2
            while index < len(data) - 9:
                if data[index] != 0xFF:
                    index += 1
                    continue
                marker = data[index + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    height, width = struct.unpack('>HH', data[index + 5:index + 9])
                    return width, height
                length = struct.unpack('>H', data[index + 2:index + 4])[0]
                index += 2 + length
    except (struct.error, IndexError):
        pass
    return None, None


def _mime_for(name: str, data: bytes) -> str | None:
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if data[:2] == b'\xff\xd8':
        return 'image/jpeg'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return MIME_BY_EXT.get(Path(name).suffix.lower())


def _keep(data: bytes, mime: str | None) -> tuple[bool, int | None, int | None]:
    if mime not in SUPPORTED_MIME or not MIN_IMAGE_BYTES <= len(data) <= MAX_IMAGE_BYTES:
        return False, None, None
    width, height = image_size(data)
    if width is not None and height is not None and min(width, height) < MIN_IMAGE_SIDE:
        return False, width, height
    return True, width, height


def _pdf_images(path: Path) -> list[tuple[str, int | None, str, bytes]]:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        return []
    found = []
    for page_no, page in enumerate(reader.pages, 1):
        try:
            images = list(page.images)
        except Exception:   # malformed image streams: skip the page's images, never fail the parse
            logger.warning('could not read images on %s page %d', path.name, page_no, exc_info=True)
            continue
        for k, image in enumerate(images, 1):
            try:
                data = image.data
            except Exception:
                continue
            found.append((f'page:{page_no}:image:{k}', page_no, image.name or '', data))
    return found


_REL_NS = '{http://schemas.openxmlformats.org/package/2006/relationships}'


def _slide_media(archive: zipfile.ZipFile) -> list[tuple[str, int | None, str, bytes]]:
    names = set(archive.namelist())
    slides = sorted((name for name in names if re.fullmatch(r'ppt/slides/slide\d+\.xml', name)),
                    key=lambda name: int(re.search(r'(\d+)\.xml$', name).group(1)))
    found = []
    for slide in slides:
        number = int(re.search(r'(\d+)\.xml$', slide).group(1))
        rels_name = f'ppt/slides/_rels/slide{number}.xml.rels'
        if rels_name not in names:
            continue
        root = ElementTree.fromstring(archive.read(rels_name))
        k = 0
        for rel in root.iter(f'{_REL_NS}Relationship'):
            if not rel.get('Type', '').endswith('/image'):
                continue
            target = os.path.normpath(os.path.join('ppt/slides', rel.get('Target', ''))).replace('\\', '/')
            if target in names:
                k += 1
                found.append((f'slide:{number}:image:{k}', number, target, archive.read(target)))
    return found


def _zip_media(archive: zipfile.ZipFile, folder_pattern: str) -> list[tuple[str, int | None, str, bytes]]:
    names = sorted(name for name in archive.namelist() if re.match(folder_pattern, name))
    return [(f'image:{k}', None, name, archive.read(name)) for k, name in enumerate(names, 1)]


def extract_images(path: str | Path, limit: int | None = None) -> list[ExtractedImage]:
    """Embedded images worth summarising, in document order. Never raises (returns [] on any read problem)."""
    path = Path(path)
    cap = max_images_per_file() if limit is None else limit
    if cap <= 0:
        return []
    suffix = path.suffix.lower()
    try:
        if suffix == '.pdf':
            raw = _pdf_images(path)
        elif suffix == '.pptx':
            with zipfile.ZipFile(path) as archive:
                raw = _slide_media(archive)
        elif suffix == '.docx':
            with zipfile.ZipFile(path) as archive:
                raw = _zip_media(archive, r'word/media/')
        elif suffix == '.hwpx':
            with zipfile.ZipFile(path) as archive:
                raw = _zip_media(archive, r'BinData/')
        else:
            return []
    except Exception:
        logger.warning('image extraction failed for %s', path.name, exc_info=True)
        return []
    seen, images = set(), []
    for locator, page_no, name, data in raw:
        mime = _mime_for(name, data)
        keep, width, height = _keep(data, mime)
        digest = hashlib.sha256(data).digest()
        if not keep or digest in seen:
            continue
        seen.add(digest)
        images.append(ExtractedImage(locator, page_no, mime, data, width, height))
        if len(images) >= cap:
            break
    return images
