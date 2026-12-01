"""PDF text extraction with scanned-page detection and OCR fallback."""
from __future__ import annotations

import io
from pathlib import Path
from typing import List

import fitz  # PyMuPDF

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.services.cv_parser.base import ParseResult, ParserError, clean_text

logger = get_logger(__name__)

# A column has to hold a real share of the page's text to be treated as one,
# and the gap between columns has to be wide enough that it is a gutter rather
# than the space between two words.
_MIN_COLUMN_SHARE = 0.15
_MIN_GUTTER_POINTS = 18.0


def _joined_with_ocr(text: str, ocr_text: str) -> str:
    """Add OCR text to a page's own text, unless it is the same text again.

    A page with a thin text layer is OCR'd as well, and on a page whose few
    words the OCR also picked up that used to store the whole lot twice -
    duplicated roles, duplicated dates, read twice by the model.
    """
    if not text.strip():
        return ocr_text
    words = text.lower().split()
    if words:
        from_ocr = set(ocr_text.lower().split())
        already_there = sum(1 for word in words if word in from_ocr)
        if already_there >= len(words) * 0.9:
            return ocr_text
    return f"{text}\n\n{ocr_text}"


def _page_lines(page) -> List[tuple]:
    """Every line of text on the page as ``(x0, y0, x1, text)``.

    Lines rather than blocks: PyMuPDF merges a left-column line and the
    right-column line beside it into one block spanning the whole page, so block
    geometry cannot tell the columns apart. Line geometry can.
    """
    lines: List[tuple] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
            if not text:
                continue
            x0, y0, x1, _ = line["bbox"]
            lines.append((x0, y0, x1, text))
    return lines


def _page_text(page) -> str:
    """The page's text in the order a person reads it.

    A two-column CV read straight off the file interleaves the columns: a job
    title from the left column, then a skill from the right, then the employer,
    then the next skill. No model can untangle that, and roles lose their dates.
    Here the lines are grouped into columns and each column is read top to
    bottom before the next one starts. A page that is not in columns is sorted
    top to bottom, left to right, which is the same thing.
    """
    try:
        lines = _page_lines(page)
    except Exception:  # noqa: BLE001 - any oddity falls back to plain extraction
        return page.get_text("text") or ""

    plain = page.get_text("text") or ""
    if not lines:
        return plain

    ordered = "\n".join(
        text
        for column in _split_into_columns(lines, page.rect.width)
        for _, _, _, text in sorted(column, key=lambda line: (round(line[1], 1), round(line[0], 1)))
    )
    # Never lose text to the clever path: if it came back materially shorter
    # than plain extraction, something was missed and plain wins.
    if len(ordered.split()) < len(plain.split()) * 0.95:
        return plain
    return ordered


def _split_into_columns(lines: List[tuple], page_width: float) -> List[List[tuple]]:
    """Group lines into columns, left to right. One column means one group.

    A line wider than most of the page - the name at the top, a full-width
    heading - belongs to no column and is kept with the left one, in its own
    place by height, so a header still reads before the columns under it.
    """
    if page_width <= 0 or len(lines) < 6:
        return [lines]

    full_width = [line for line in lines if (line[2] - line[0]) > page_width * 0.6]
    narrow = [line for line in lines if line not in full_width]
    if len(narrow) < 4 or len(full_width) > len(lines) * 0.25:
        return [lines]  # mostly full-width text: one column

    total_text = sum(len(line[3]) for line in narrow)
    best: tuple | None = None
    best_gap = _MIN_GUTTER_POINTS
    for edge in sorted({round(line[2], 1) for line in narrow}):
        left = [line for line in narrow if line[2] <= edge]
        right = [line for line in narrow if line[0] >= edge]
        if len(left) + len(right) != len(narrow) or not left or not right:
            continue  # a line crosses this band, so it is not a gutter
        gap = min(line[0] for line in right) - max(line[2] for line in left)
        if gap < best_gap:
            continue
        left_share = sum(len(line[3]) for line in left) / max(total_text, 1)
        if not (_MIN_COLUMN_SHARE <= left_share <= 1 - _MIN_COLUMN_SHARE):
            continue  # a margin note or a page number, not a column
        best, best_gap = (left, right), gap

    if best is None:
        return [lines]
    left, right = best
    return [left + full_width, right]


def parse_pdf(path: Path) -> ParseResult:
    """Extract text from a PDF, running OCR on pages that carry no text layer."""
    settings = get_settings()
    warnings: List[str] = []

    try:
        document = fitz.open(path, filetype="pdf")
    except Exception as exc:
        raise ParserError("This PDF is damaged or is not really a PDF, so it could not be opened.") from exc

    try:
        if document.is_encrypted:
            # Many CVs are protected with an empty owner password.
            if not document.authenticate(""):
                raise ParserError("PDF is password protected and cannot be read.")
            warnings.append("PDF was encrypted with an empty password.")

        page_count = document.page_count
        if page_count == 0:
            raise ParserError("PDF contains no pages.")

        page_texts: List[str] = []
        empty_pages: List[int] = []

        for index in range(page_count):
            page = document.load_page(index)
            # Column-aware: a two-column CV read straight off the file comes out
            # with the columns interleaved, which no model can untangle.
            text = _page_text(page)
            if len(text.strip()) < settings.ocr.text_threshold_chars:
                empty_pages.append(index)
            page_texts.append(text)

        combined = clean_text("\n\n".join(page_texts))
        # A page with almost no text but an image on it is a scan, not a blank page.
        is_scanned = len(empty_pages) >= max(1, page_count // 2) and len(combined) < 400
        method = "text"

        if is_scanned:
            if not settings.ocr.enabled:
                warnings.append(
                    "This PDF has no text layer and OCR is disabled in Settings, so it could not be read."
                )
            else:
                ocr_text, ocr_warnings, engine = _ocr_pages(document, empty_pages, page_count)
                warnings.extend(ocr_warnings)
                if ocr_text.strip():
                    combined = clean_text(_joined_with_ocr(combined, ocr_text))
                    method = "ocr" if not page_texts or not any(t.strip() for t in page_texts) else "text+ocr"
                    warnings.append(f"Scanned PDF read with {engine} OCR.")
        elif empty_pages and settings.ocr.enabled:
            # A mostly-text CV with one image page, e.g. a scanned certificate.
            ocr_text, ocr_warnings, engine = _ocr_pages(document, empty_pages, page_count)
            warnings.extend(ocr_warnings)
            if ocr_text.strip():
                combined = clean_text(_joined_with_ocr(combined, ocr_text))
                method = "text+ocr"
                warnings.append(f"{len(empty_pages)} image page(s) read with {engine} OCR.")

        if not combined.strip():
            warnings.append("No text could be extracted from this PDF.")

        return ParseResult(
            text=combined,
            page_count=page_count,
            method=method,
            is_scanned=is_scanned,
            warnings=warnings,
        )
    finally:
        document.close()


def _ocr_pages(document: "fitz.Document", page_indices: List[int], page_count: int):
    """Rasterise the given pages and OCR them."""
    from backend.services.ocr.engine import OCRUnavailableError, ocr_images

    settings = get_settings().ocr
    targets = page_indices[: settings.max_pages]
    warnings: List[str] = []
    if len(page_indices) > len(targets):
        warnings.append(
            f"Only the first {settings.max_pages} image pages were sent to OCR "
            f"(the file has {len(page_indices)}). Raise OCR_MAX_PAGES to read more."
        )

    try:
        from PIL import Image
    except ImportError:
        return "", ["Pillow is not installed, so scanned pages cannot be rendered for OCR."], "none"

    images = []
    zoom = settings.dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    for index in targets:
        try:
            pixmap = document.load_page(index).get_pixmap(matrix=matrix, alpha=False)
            images.append(Image.open(io.BytesIO(pixmap.tobytes("png"))))
        except Exception as exc:
            warnings.append(f"Page {index + 1} could not be rendered for OCR: {exc}")

    if not images:
        return "", warnings, "none"

    try:
        result = ocr_images(images)
    except OCRUnavailableError as exc:
        warnings.append(str(exc))
        return "", warnings, "none"
    finally:
        for image in images:
            try:
                image.close()
            except Exception:
                pass

    warnings.extend(result.warnings)
    return result.text, warnings, result.engine


def pdf_metadata(path: Path) -> dict:
    """Lightweight probe used by the folder scanner before full parsing."""
    try:
        with fitz.open(path) as document:
            return {
                "pages": document.page_count,
                "encrypted": document.is_encrypted,
                "title": (document.metadata or {}).get("title") or "",
            }
    except Exception:
        return {"pages": 0, "encrypted": False, "title": ""}
