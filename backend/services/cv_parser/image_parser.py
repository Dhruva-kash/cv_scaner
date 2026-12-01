"""Photos and scans of CVs saved as image files, read with OCR."""
from __future__ import annotations

from pathlib import Path
from typing import List

from backend.services.cv_parser.base import ParseResult, ParserError, clean_text

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")

# A phone photo can be 4000+ pixels on a side; beyond this OCR only gets slower.
_MAX_SIDE = 4000


def parse_image(path: Path) -> ParseResult:
    from PIL import Image, ImageOps, ImageSequence

    from backend.core.config import get_settings
    from backend.services.ocr.engine import OCRUnavailableError, ocr_images

    settings = get_settings().ocr
    if not settings.enabled:
        raise ParserError("OCR is turned off in Settings, so image files cannot be read.")

    try:
        with Image.open(path) as source:
            # Every page of a multi-page TIFF, upright as the camera recorded it.
            frames = [ImageOps.exif_transpose(frame.copy()).convert("RGB") for frame in ImageSequence.Iterator(source)]
    except Exception as exc:
        raise ParserError("This image could not be opened. It may be damaged or in an unsupported format.") from exc

    warnings: List[str] = []
    if len(frames) > settings.max_pages:
        warnings.append(f"Only the first {settings.max_pages} of {len(frames)} pages were read.")
        frames = frames[: settings.max_pages]
    for frame in frames:
        if max(frame.size) > _MAX_SIDE:
            frame.thumbnail((_MAX_SIDE, _MAX_SIDE))

    try:
        result = ocr_images(frames)
    except OCRUnavailableError as exc:
        raise ParserError(str(exc)) from exc

    warnings.extend(result.warnings)
    warnings.append(f"Image read with {result.engine} OCR; check names and dates against the original.")
    return ParseResult(
        text=clean_text(result.text), page_count=len(frames), method="ocr", is_scanned=True, warnings=warnings
    )
