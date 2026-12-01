"""Plain text, Markdown and RTF extraction."""
from __future__ import annotations

import re
from pathlib import Path
from typing import List

from backend.services.cv_parser.base import ParseResult, ParserError, clean_text

_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")
_BOMS = (
    (b"\xff\xfe\x00\x00", "utf-32-le"), (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"),
)

# Minimal RTF handling: control words, groups and escaped characters.
_RTF_UNICODE_RE = re.compile(r"\\u(-?\d+)\??")
_RTF_HEX_RE = re.compile(r"\\'([0-9a-fA-F]{2})")
_RTF_CONTROL_RE = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?")
_RTF_DISCARD_GROUP_RE = re.compile(
    r"\{\\\*?\\(?:fonttbl|colortbl|stylesheet|info|pict|object|themedata|latentstyles)[^{}]*(?:\{[^{}]*\}[^{}]*)*\}"
)


def read_text_file(path: Path) -> str:
    """Read a text file, trying encodings in order of likelihood on Windows.

    Notepad's "Unicode" option writes UTF-16, which every 8-bit encoding
    "decodes" into text with a NUL between each letter, so byte-order marks and
    the tell-tale NUL pattern are checked first.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ParserError(f"File could not be read: {exc}") from exc

    for bom, encoding in _BOMS:
        if raw.startswith(bom):
            return raw[len(bom):].decode(encoding.replace("-sig", ""), errors="replace")

    sample = raw[:4000]
    if sample and sample.count(b"\x00") > len(sample) // 4:
        # Mostly-ASCII UTF-16 without a BOM: the zeros sit on odd bytes for LE.
        little_endian = sample[1::2].count(b"\x00") > sample[0::2].count(b"\x00")
        return raw.decode("utf-16-le" if little_endian else "utf-16-be", errors="replace")

    for encoding in _ENCODINGS:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def parse_txt(path: Path) -> ParseResult:
    raw = read_text_file(path)
    text = clean_text(raw)
    warnings: List[str] = [] if text.strip() else ["The file is empty."]
    return ParseResult(text=text, page_count=0, method="plain", warnings=warnings)


def parse_rtf(path: Path) -> ParseResult:
    """Strip RTF markup without requiring an extra dependency."""
    raw = read_text_file(path)
    warnings: List[str] = []

    try:
        from striprtf.rtf_to_text import rtf_to_text  # type: ignore

        text = clean_text(rtf_to_text(raw, errors="ignore"))
    except ImportError:
        text = clean_text(_strip_rtf(raw))
        warnings.append(
            "RTF was read with the built-in stripper. Install striprtf for higher fidelity."
        )

    if not text.strip():
        warnings.append("No text could be extracted from this RTF file.")
    return ParseResult(text=text, page_count=0, method="rtf", warnings=warnings)


def _strip_rtf(raw: str) -> str:
    text = _RTF_DISCARD_GROUP_RE.sub(" ", raw)
    text = _RTF_UNICODE_RE.sub(lambda m: _safe_chr(int(m.group(1))), text)
    text = _RTF_HEX_RE.sub(lambda m: _safe_chr(int(m.group(1), 16)), text)
    text = text.replace("\\par", "\n").replace("\\line", "\n").replace("\\tab", "\t")
    text = _RTF_CONTROL_RE.sub(" ", text)
    text = text.replace("{", " ").replace("}", " ")
    return text


def _safe_chr(code: int) -> str:
    if code < 0:
        code += 65536
    return chr(code) if 0 <= code <= 0x10FFFF else ""
