"""Shared parser result type and text cleanup."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List


@dataclass
class ParseResult:
    text: str
    page_count: int = 0
    method: str = "text"          # text | ocr | text+ocr | docx | plain
    is_scanned: bool = False
    warnings: List[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return len(self.text)

    @property
    def is_usable(self) -> bool:
        """Enough content to be worth an LLM call."""
        return self.char_count >= 60


class ParserError(RuntimeError):
    """The document could not be read at all."""


# Ligatures and lookalike punctuation that PDF extraction commonly emits.
_REPLACEMENTS = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", "−": "-", " ": " ",
    "•": "* ", "●": "* ", "▪": "* ", "·": "* ", "‣": "* ",
}

# Characters no reader sees but that break matching: a zero-width space inside
# "Snow​flake" or an email makes the grounding check discard a real skill or
# address. Also control bytes, BOMs, soft hyphens and bidi overrides.
_INVISIBLE_RE = re.compile("[­​-‏‪-‮⁠-⁤⁦-⁩﻿]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_TRAILING_SPACE_RE = re.compile(r"[ \t]+\n")
_WIDE_SPACE_RE = re.compile(r"[ \t]{3,}")
# A word split across a line break by hyphenation, e.g. "engi-\nneering".
_HYPHEN_BREAK_RE = re.compile(r"(\w)-\n(\w)")
# Bullet glyphs become "* ", which doubles the space when the source already
# had one after the bullet.
_BULLET_SPACE_RE = re.compile(r"\*[ \t]{2,}")


def clean_text(text: str) -> str:
    """Normalise extracted text without discarding layout that carries meaning."""
    if not text:
        return ""
    for source, target in _REPLACEMENTS.items():
        text = text.replace(source, target)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE_RE.sub("", text)
    text = _CONTROL_RE.sub(" ", text)
    text = _HYPHEN_BREAK_RE.sub(r"\1\2", text)
    text = _BULLET_SPACE_RE.sub("* ", text)
    # Wide runs are column gaps in a two-column CV; a separator keeps the
    # columns from merging into one unreadable line.
    text = _WIDE_SPACE_RE.sub("  |  ", text)
    text = _TRAILING_SPACE_RE.sub("\n", text)
    text = _MULTI_BLANK_RE.sub("\n\n", text)
    return text.strip()
