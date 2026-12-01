"""Folder scanning and format dispatch.

The scanner walks a recruiter-chosen directory, validates each entry against the
path and size rules in ``core.security``, and reports a per-format breakdown
before anything is parsed (requirement 6).
"""
from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.core.security import PathSecurityError, is_safe_directory, resolve_within
from backend.services.cv_parser.base import ParseResult, ParserError
from backend.services.cv_parser.docx_parser import parse_docx
from backend.services.cv_parser.image_parser import IMAGE_EXTENSIONS, parse_image
from backend.services.cv_parser.pdf_parser import parse_pdf
from backend.services.cv_parser.text_parser import parse_rtf, parse_txt

logger = get_logger(__name__)

PARSERS: Dict[str, Callable[[Path], ParseResult]] = {
    ".pdf": parse_pdf,
    ".docx": parse_docx,
    ".txt": parse_txt,
    ".md": parse_txt,
    ".rtf": parse_rtf,
    **{extension: parse_image for extension in IMAGE_EXTENSIONS},
}

_FORMAT_NAMES = {".pdf": "PDF", ".docx": "Word document", ".rtf": "RTF document", ".png": "image"}

# Formats we recognise but cannot read, reported so the recruiter knows why a
# file was skipped instead of silently losing it.
UNSUPPORTED_HINTS: Dict[str, str] = {
    ".doc": "Legacy Word format. Save as .docx and rescan.",
    ".odt": "OpenDocument. Save as .docx or .pdf and rescan.",
    ".pages": "Apple Pages. Export as .pdf and rescan.",
    ".heic": "iPhone photo format. Export it as JPEG and rescan.",
    ".zip": "Archive. Extract it and rescan the folder.",
    ".htm": "Web page. Save as .pdf and rescan.",
    ".html": "Web page. Save as .pdf and rescan.",
}

# System files that sit in every folder and are never CVs.
_IGNORED_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}

_OLE_MESSAGE = (
    "This is a legacy Word .doc file or a password-protected Office document. "
    "Save it as an unprotected .docx or PDF and rescan."
)


def sniff_format(path: Path) -> Optional[str]:
    """The format a file really is, from its first bytes: an extension, "ole", or None.

    CVs arrive renamed by download portals and email clients, so a PDF called
    ".docx" is common. Only unambiguous binary signatures are trusted.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    if head.startswith(b"%PDF"):
        return ".pdf"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as package:
                return ".docx" if "word/document.xml" in package.namelist() else None
        except (zipfile.BadZipFile, OSError):
            return None
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "ole"
    if head.startswith(b"{\\rtf"):
        return ".rtf"
    if head.startswith(b"\x89PNG"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return None


@dataclass
class ScannedFile:
    path: Path
    filename: str
    extension: str
    size_bytes: int

    @property
    def size_mb(self) -> float:
        return round(self.size_bytes / (1024 * 1024), 2)


@dataclass
class SkippedFile:
    filename: str
    reason: str


@dataclass
class ScanResult:
    directory: str
    files: List[ScannedFile] = field(default_factory=list)
    skipped: List[SkippedFile] = field(default_factory=list)
    by_extension: Dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.files)

    def to_dict(self) -> dict:
        return {
            "directory": self.directory,
            "total": self.total,
            "by_extension": self.by_extension,
            "skipped": [{"filename": s.filename, "reason": s.reason} for s in self.skipped],
            "files": [
                {"filename": f.filename, "path": str(f.path), "extension": f.extension, "size_mb": f.size_mb}
                for f in self.files
            ],
        }


def scan_directory(directory: str, recursive: bool = True) -> ScanResult:
    """Enumerate readable CV files under ``directory``."""
    ok, resolved_or_error = is_safe_directory(directory)
    if not ok:
        raise ValueError(resolved_or_error)

    root = Path(resolved_or_error)
    settings = get_settings().processing
    allowed = {e if e.startswith(".") else f".{e}" for e in settings.allowed_extensions}
    max_bytes = settings.max_file_mb * 1024 * 1024

    result = ScanResult(directory=str(root))
    iterator = root.rglob("*") if recursive else root.glob("*")

    for entry in iterator:
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue

        name = entry.name
        # Office lock files, macOS resource forks and folder metadata.
        if name.startswith(("~$", "._")) or name.lower() in _IGNORED_NAMES:
            continue

        extension = entry.suffix.lower()
        if not extension:
            # A CV saved without an extension is still readable when its bytes say what it is.
            extension = sniff_format(entry) or ""
            if extension not in PARSERS:
                result.skipped.append(SkippedFile(name, "The file has no extension, so its type is unknown."))
                continue
        if extension not in allowed:
            if extension in UNSUPPORTED_HINTS:
                reason = UNSUPPORTED_HINTS[extension]
            elif extension in PARSERS:
                reason = f"{extension} files are not in the allowed file types (ALLOWED_EXTENSIONS)."
            else:
                reason = f"{extension} is not a CV format this application reads."
            result.skipped.append(SkippedFile(name, reason))
            continue
        if extension not in PARSERS:
            result.skipped.append(SkippedFile(name, UNSUPPORTED_HINTS.get(extension, f"No reader for {extension} files.")))
            continue

        try:
            # Rejects symlinks that resolve outside the chosen folder.
            safe_path = resolve_within(root, entry)
        except PathSecurityError:
            result.skipped.append(SkippedFile(name, "Path resolves outside the selected folder."))
            continue

        try:
            size = safe_path.stat().st_size
        except OSError as exc:
            result.skipped.append(SkippedFile(name, f"File is not readable: {exc}"))
            continue

        if size == 0:
            result.skipped.append(SkippedFile(name, "File is empty."))
            continue
        if size > max_bytes:
            result.skipped.append(
                SkippedFile(name, f"File is {size / 1024 / 1024:.1f} MB, above the {settings.max_file_mb} MB limit.")
            )
            continue

        result.files.append(
            ScannedFile(path=safe_path, filename=name, extension=extension, size_bytes=size)
        )
        result.by_extension[extension] = result.by_extension.get(extension, 0) + 1

    result.files.sort(key=lambda f: f.filename.lower())
    logger.info("Scanned %s: %d usable files, %d skipped", root, result.total, len(result.skipped))
    return result


def parse_file(path: Path) -> ParseResult:
    """Parse one document by what it really is, falling back to its extension."""
    if not path.exists():
        raise ParserError("File no longer exists on disk.")
    extension = path.suffix.lower()
    actual = sniff_format(path)
    if actual == "ole":
        raise ParserError(_OLE_MESSAGE)

    same_kind = actual in IMAGE_EXTENSIONS and extension in IMAGE_EXTENSIONS
    read_as = actual if actual in PARSERS and not same_kind else extension
    parser = PARSERS.get(read_as)
    if parser is None:
        hint = UNSUPPORTED_HINTS.get(extension, "")
        raise ParserError(f"Unsupported file type '{extension or 'no extension'}'. {hint}".strip())

    result = parser(path)
    if read_as != extension and extension:
        kind = _FORMAT_NAMES.get(".png" if read_as in IMAGE_EXTENSIONS else read_as, read_as)
        result.warnings.append(f"This file is really a {kind} with a {extension} name; it was read as a {kind}.")
    return result


def file_hash(path: Path, chunk_size: int = 1 << 20) -> str:
    """SHA-256 of the file bytes, used for exact duplicate detection."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def text_fingerprint(text: str) -> Optional[str]:
    """Hash of normalised text, so two exports of the same CV collide."""
    if not text:
        return None
    normalised = " ".join(text.lower().split())
    if len(normalised) < 50:
        return None
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()
