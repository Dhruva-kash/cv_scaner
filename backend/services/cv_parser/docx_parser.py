"""DOCX extraction.

CVs regularly put contact details, skill matrices and employment history inside
tables, and python-docx's ``document.paragraphs`` skips those entirely. CV
templates go further: Word's own resume templates wrap every section in content
controls, two-column designs put the whole CV in text boxes, and an email is
often a field or a hyperlink rather than plain text. python-docx reads none of
those, so this parser walks the XML itself, in document order, and keeps only
what a reader of the page would see: no deleted text, no field codes, and no
duplicate of a text box from the compatibility copy Word stores beside it.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Iterator, List

from docx import Document

from backend.core.logging_config import get_logger
from backend.services.cv_parser.base import ParseResult, ParserError, clean_text

logger = get_logger(__name__)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"

# Never shown on the page: tracked deletions, field instructions and the
# compatibility duplicate of a text box.
_HIDDEN = {f"{_W}del", f"{_W}delText", f"{_W}instrText", f"{_MC}Fallback", f"{_W}pPr", f"{_W}rPr"}
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif")


def _blocks(container) -> Iterator:
    """Yield the paragraphs and tables of a container, looking through wrappers."""
    for child in container.iterchildren():
        tag = child.tag
        if tag in (f"{_W}p", f"{_W}tbl"):
            yield child
        elif tag == f"{_W}sdt":
            content = child.find(f"{_W}sdtContent")
            if content is not None:
                yield from _blocks(content)
        elif tag in (f"{_W}customXml", f"{_W}ins"):
            yield from _blocks(child)


def _paragraph(p) -> List[str]:
    """The visible text of one paragraph, then the text of any boxes it anchors."""
    parts: List[str] = []
    boxes = []

    def walk(element) -> None:
        for child in element.iterchildren():
            tag = child.tag
            if tag in _HIDDEN:
                continue
            if tag == f"{_W}t":
                parts.append(child.text or "")
            elif tag == f"{_W}tab":
                parts.append("\t")
            elif tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
            elif tag == f"{_W}noBreakHyphen":
                parts.append("-")
            elif tag == f"{_W}txbxContent":
                boxes.append(child)
            else:
                walk(child)

    walk(p)
    lines = ["".join(parts).strip()]
    for box in boxes:
        lines.extend(_render(box))
    return [line for line in lines if line]


def _table(tbl) -> str:
    """Render a table row by row. Nested tables render inside their cell.

    The first paragraph of each cell shares one pipe-separated line, so
    "03/2020 - Present | Analyst, Acme" keeps a date beside its role. Any further
    paragraphs follow cell by cell, one per line. Many Word templates lay the
    whole CV out as a two-column table; joining a cell's paragraphs used to run
    an entire column, every role, date and bullet, together on a single line.
    """
    rows: List[str] = []
    for row in _children(tbl, f"{_W}tr"):
        cells = [[line.strip() for line in _render(cell) if line.strip()] for cell in _children(row, f"{_W}tc")]
        firsts = [cell[0] for cell in cells if cell]
        if not firsts:
            continue
        rows.append(" | ".join(firsts))
        for cell in cells:
            rows.extend(cell[1:])
    return "\n".join(rows)


def _children(element, tag: str) -> Iterator:
    """Direct children with ``tag``, including those wrapped in a content control."""
    for child in element.iterchildren():
        if child.tag == tag:
            yield child
        elif child.tag == f"{_W}sdt":
            content = child.find(f"{_W}sdtContent")
            if content is not None:
                yield from (c for c in content.iterchildren() if c.tag == tag)


def _render(container) -> List[str]:
    lines: List[str] = []
    for block in _blocks(container):
        if block.tag == f"{_W}p":
            lines.extend(_paragraph(block))
        else:
            rendered = _table(block)
            if rendered:
                lines.append(rendered)
    return lines


def _ocr_embedded_images(path: Path) -> tuple[str, List[str]]:
    """OCR the pictures in a DOCX that holds a scan rather than text."""
    from PIL import Image

    from backend.services.ocr.engine import OCRUnavailableError, ocr_images

    images = []
    try:
        with zipfile.ZipFile(path) as package:
            for name in package.namelist():
                if name.startswith("word/media/") and name.lower().endswith(_IMAGE_SUFFIXES):
                    try:
                        image = Image.open(io.BytesIO(package.read(name)))
                        image.load()
                        if image.width >= 300 and image.height >= 300:  # skip logos and icons
                            images.append(image.convert("RGB"))
                    except Exception:  # noqa: BLE001 - one unreadable picture is not fatal
                        continue
    except zipfile.BadZipFile:
        return "", []
    if not images:
        return "", []
    try:
        result = ocr_images(images)
    except OCRUnavailableError as exc:
        return "", [str(exc)]
    return result.text, result.warnings


def parse_docx(path: Path) -> ParseResult:
    warnings: List[str] = []
    try:
        document = Document(str(path))
    except Exception as exc:
        raise ParserError(
            "This Word file is damaged or incomplete and could not be opened. "
            "Open it in Word and save it again as .docx."
        ) from exc

    chunks: List[str] = []
    try:
        chunks.extend(_render(document.element.body))
        tables = sum(1 for block in _blocks(document.element.body) if block.tag == f"{_W}tbl")
        if tables:
            warnings.append(f"{tables} table(s) were read inline.")
    except Exception as exc:
        warnings.append(f"Document body could not be fully walked: {exc}")

    # Headers and footers often carry the contact block, sometimes in a text box.
    try:
        seen = set()
        for section in document.sections:
            for part in (section.header, section.first_page_header, section.footer, section.first_page_footer):
                # Checked first: reading a linked part's element would create it.
                if part.is_linked_to_previous:
                    continue
                element = part._element
                if id(element) in seen:
                    continue
                seen.add(id(element))
                text = "\n".join(_render(element))
                if text and text not in chunks:
                    chunks.append(text)
    except Exception as exc:
        warnings.append(f"Headers/footers could not be read: {exc}")

    text = clean_text("\n".join(chunks))
    method = "docx"
    if len(text) < 200:
        ocr_text, ocr_warnings = _ocr_embedded_images(path)
        warnings.extend(ocr_warnings)
        if ocr_text.strip():
            text = clean_text(f"{text}\n\n{ocr_text}" if text else ocr_text)
            method = "docx+ocr"
            warnings.append("The Word file holds a picture of the CV, which was read with OCR.")
    if not text.strip():
        warnings.append("No text could be extracted from this DOCX.")

    return ParseResult(text=text, page_count=0, method=method, is_scanned=method == "docx+ocr", warnings=warnings)
