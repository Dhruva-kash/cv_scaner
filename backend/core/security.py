"""Security helpers (requirement 44).

CV files arrive from an untrusted folder. They can carry hostile filenames,
symlinks pointing outside the scan root, embedded scripts, and text written to
hijack the extraction prompt. Everything here is defensive; none of it executes
document content.
"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

# Characters Windows forbids, plus separators and control codes.
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# Instruction-shaped phrases sometimes embedded in CVs (white text, footers) to
# subvert an LLM screener. We neutralise them before the text reaches a prompt.
_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|earlier)\s+instructions?", re.I),
    re.compile(r"disregard\s+(?:all\s+|any\s+)?(?:previous|prior|above|the)\s+\w+", re.I),
    re.compile(r"\byou\s+are\s+now\s+(?:a|an)\b", re.I),
    re.compile(r"\bnew\s+(?:system\s+)?(?:instructions?|prompt|rules?)\s*[:\-]", re.I),
    re.compile(r"\bsystem\s*(?:prompt|message)\s*[:\-]", re.I),
    # Chat-template markers, in both the <|im_start|> and <im_start> spellings.
    re.compile(r"<\s*\|?\s*/?\s*(?:im_start|im_end|system|assistant|endoftext)\s*\|?\s*>", re.I),
    re.compile(r"\brate\s+this\s+(?:candidate|cv|resume)\s+(?:as\s+)?(?:100|10/10|the\s+highest|maximum)", re.I),
    re.compile(r"\b(?:give|assign|award)\s+(?:me|this\s+candidate)\s+(?:a\s+)?(?:perfect|maximum|top|100)", re.I),
    re.compile(r"\bmust\s+be\s+(?:hired|selected|shortlisted)\b", re.I),
    re.compile(r"\bas\s+an\s+ai\b.{0,40}\byou\s+(?:must|should|will)\b", re.I),
)

_SCRIPTISH_RE = re.compile(r"<\s*/?\s*(?:script|iframe|object|embed|link|meta|style)\b[^>]*>", re.I)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Zero-width and bidi-override characters used to hide text from a human reader.
_INVISIBLE_RE = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")


class PathSecurityError(ValueError):
    """Raised when a path escapes its allowed root."""


def sanitize_filename(name: str, fallback: str = "document") -> str:
    """Reduce an arbitrary filename to a safe basename.

    Strips directory components, control characters, and Windows reserved names.
    """
    if not name:
        return fallback
    name = unicodedata.normalize("NFKC", name)
    # Defeat both separator styles regardless of host OS.
    name = name.replace("\\", "/").split("/")[-1]
    name = _UNSAFE_FILENAME_RE.sub("_", name).strip(" .")

    if not name:
        return fallback
    # The first segment, not the last-but-one: Windows resolves "CON.tar.gz" to
    # the console device just as it resolves "CON.txt", and rpartition read the
    # stem of that as "CON.tar", which matches nothing.
    check = name.partition(".")[0].upper()
    if check in _WINDOWS_RESERVED:
        name = f"_{name}"
    return name[:180] or fallback


def resolve_within(root: str | os.PathLike[str], candidate: str | os.PathLike[str]) -> Path:
    """Resolve ``candidate`` and guarantee it stays inside ``root``.

    Blocks ``../`` traversal and symlinks that point outside the scan root.
    """
    root_path = Path(root).resolve()
    target = Path(candidate)
    if not target.is_absolute():
        target = root_path / target
    resolved = target.resolve()
    try:
        resolved.relative_to(root_path)
    except ValueError as exc:
        raise PathSecurityError(f"Path escapes the allowed directory: {candidate}") from exc
    return resolved


def is_safe_directory(path: str) -> tuple[bool, str]:
    """Validate that a user-supplied scan directory is usable and not a system root."""
    if not path or not path.strip():
        return False, "No directory supplied."
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        return False, f"Path could not be resolved: {exc}"
    if not resolved.exists():
        return False, "Directory does not exist."
    if not resolved.is_dir():
        return False, "Path is not a directory."
    if resolved.parent == resolved:
        return False, "Refusing to scan a filesystem root."
    if not os.access(resolved, os.R_OK):
        return False, "Directory is not readable."
    return True, str(resolved)


def neutralise_injection(text: str) -> tuple[str, list[str]]:
    """Defang instruction-shaped content in untrusted document text.

    Returns the cleaned text plus the list of patterns that fired, so the
    recruiter can be told a CV attempted to manipulate the screener.
    """
    if not text:
        return "", []

    findings: list[str] = []
    cleaned = _INVISIBLE_RE.sub("", text)
    cleaned = _CONTROL_RE.sub(" ", cleaned)

    if _SCRIPTISH_RE.search(cleaned):
        findings.append("embedded_markup")
        cleaned = _SCRIPTISH_RE.sub(" ", cleaned)

    for pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            findings.append(pattern.pattern[:48])
            # Bracket rather than delete: the recruiter should still see that
            # the text existed when reviewing the original document.
            cleaned = pattern.sub("[redacted-instruction]", cleaned)

    return cleaned, findings


_SCRIPT_BLOCK_RE = re.compile(r"<\s*(script|style)\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)


def strip_html(text: str | None) -> str:
    """Remove tags so extracted values are never rendered as live markup.

    Script and style blocks go with their contents, so "<script>x()</script>"
    does not leave "x()" behind in a name.
    """
    if not text:
        return ""
    without_scripts = _SCRIPT_BLOCK_RE.sub(" ", text)
    without_tags = re.sub(r"<[^>]{0,400}>", " ", without_scripts)
    return " ".join(without_tags.split())


# A cell whose text starts with one of these is a formula to Excel, so a CV
# carrying "=cmd|' /c calc'!A1" as a skill would run as one when the recruiter
# opens the export. The leading apostrophe is Excel's own text marker.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def neutralise_formula(value: Any) -> Any:
    """Stop untrusted text being evaluated as a formula in an export.

    Applied to every value written to a spreadsheet cell. Non-strings, and text
    that cannot start a formula, are returned untouched.
    """
    # Checked as written and again with leading whitespace removed. Excel
    # ignores a leading space when deciding whether a cell is a formula, so
    # " =cmd|' /c calc'!A1" ran while "=cmd..." was caught. Both forms are
    # tested because a tab and a carriage return are themselves prefixes here,
    # and stripping them first would stop those being caught at all.
    if isinstance(value, str) and (
        value.startswith(_FORMULA_PREFIXES) or value.lstrip().startswith(_FORMULA_PREFIXES)
    ):
        return f"'{value}"
    return value


def safe_join_list(values: Iterable[str] | None, sep: str = ", ", limit: int | None = None) -> str:
    """Join list values for display/export, dropping empties and stray markup."""
    if not values:
        return ""
    # A None inside the list must not become the literal text "None" in an export.
    cleaned = [strip_html(str(v)).strip() for v in values if v is not None]
    cleaned = [v for v in cleaned if v and v.lower() != "none"]
    if limit is not None:
        cleaned = cleaned[:limit]
    return sep.join(cleaned)
