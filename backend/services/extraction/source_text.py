"""Reading the CV's own words and dates.

Small helpers shared by the stage-3 modules and by the repair passes: flatten a
line for comparison, recognise "present", and catch a date that cannot be right.
"""
from __future__ import annotations

import re
from typing import Optional

from backend.services.normalization.dates import (
    current_month_index,
    parse_date_token,
    to_month_index,
)


PRESENT_MARKER_RE = re.compile(
    r"\b(present|current(?:ly)?|to\s*date|till\s*date|ongoing|now|heute|aktuell|derzeit|présent|"
    r"aujourd'hui|en\s+cours|actualidad|presente|actualmente|atual|atualmente|oggi|in\s+corso|heden)\b",
    re.I,
)


def ends_after_today(end_raw: Optional[str]) -> bool:
    """True when the CV's end date has not arrived yet.

    Fixed-term work is written with the date it finishes - "Sep 2026 - Dec
    2026" - and read in November that is a job the candidate holds, not one
    they have left. The months counted still stop at today; what this settles
    is that the profile shows the role as current.
    """
    parsed = parse_date_token(end_raw, is_end=True) if (end_raw or "").strip() else None
    return bool(parsed and to_month_index(parsed) > current_month_index())


def dates_run_backwards(start_raw: Optional[str], end_raw: Optional[str]) -> bool:
    """True when a role's end date is written before its start date."""
    if not start_raw or not end_raw:
        return False
    start, end = parse_date_token(start_raw), parse_date_token(end_raw, is_end=True)
    if not start or not end:
        return False
    return to_month_index(end) < to_month_index(start)


def squash(text: str) -> str:
    return " ".join(text.lower().split())
