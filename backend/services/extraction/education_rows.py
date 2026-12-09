"""Stage 3b: turn the model's qualifications into education rows.

A qualification usually carries one year, and which year it is decides whether
the candidate has the degree: "2016" alone is a graduation, "since 2016" is a
course still running. Both are read off the CV line the entry came from.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from backend.core.security import strip_html
from backend.schemas.cv import CVExtraction
from backend.services.extraction.source_text import PRESENT_MARKER_RE, squash
from backend.services.normalization.education import extract_specialization, normalize_degree


_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
# Wording that makes a lone year the start of a degree rather than its end.
_STUDY_START_RE = re.compile(
    r"\b(?:since|from|start(?:ed|ing)?(?:\s+in)?|commenced|enrolled(?:\s+in)?|seit|depuis|desde)\s*:?\s+"
    r"(?:[^\W\d_]+\.?\s+)?(?:19|20)\d{2}\b|\b(?:pursuing|in\s+progress)\b",
    re.I,
)


def _date_line(lines: List[str], index: int) -> Optional[str]:
    """``lines[index]`` when it is a short line carrying a year, such as "2016"."""
    if 0 <= index < len(lines) and len(lines[index]) <= 30 and _YEAR_RE.search(lines[index]):
        return lines[index]
    return None


def _lone_year_is_graduation(entry: Any, source_text: Optional[str]) -> bool:
    """True when the model filed a degree's only year as its start year.

    "BSc Computer Science, University of Lagos, 2016" means graduated in 2016,
    but models often return it as start_year. This is confirmed against the CV
    line naming the degree (else the institution), or the short date line just
    after or before it, where PDFs with right-aligned or left-column dates put
    the year. "2019 - 2023", "2022 - Present" or "since 2024" stay as the model
    read them.
    """
    if entry.graduation_year or not entry.start_year or not source_text:
        return False
    year = str(entry.start_year)
    lines = [squash(line) for line in source_text.splitlines()]
    for anchor in (entry.degree, entry.institution):
        anchor = squash(anchor or "")
        if len(anchor) < 4:
            continue
        for index, line in enumerate(lines):
            if anchor not in line:
                continue
            nearby = (line, _date_line(lines, index + 1), _date_line(lines, index - 1))
            dated = next((text for text in nearby if text and year in text), None)
            if dated is None:
                continue
            together = line if dated == line else f"{line} {dated}"
            return (
                len(set(_YEAR_RE.findall(together))) == 1
                and not PRESENT_MARKER_RE.search(together)
                and not _STUDY_START_RE.search(together)
            )
    return False


# "to date", "present": studies that have not finished, so there is no
# graduation year to take.
_STILL_STUDYING_RE = re.compile(r"present|current|ongoing|to\s+date|now|expected", re.I)


def _years_from_text(entry: Any, source_text: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    """``(start_year, graduation_year)`` for a qualification the model dated not at all.

    Read off the CV line naming the degree - or the institution, or the short
    date line beside it - the same places a lone year is confirmed from. A
    range gives both years, a range that runs to "Present" gives only the
    start, and a single year is the year it was finished. Nothing is invented:
    a qualification whose CV line carries no year keeps none.
    """
    if entry.start_year or entry.graduation_year or not source_text:
        return None, None

    lines = [squash(line) for line in source_text.splitlines()]
    for anchor_text in (entry.degree, entry.institution):
        needle = squash(anchor_text or "")
        if len(needle) < 4:
            continue
        for index, line in enumerate(lines):
            if needle not in line:
                continue
            for text in (line, _date_line(lines, index + 1), _date_line(lines, index - 1)):
                if not text:
                    continue
                years = [int(found) for found in _YEAR_RE.findall(text)]
                if not years:
                    continue
                if len(years) >= 2:
                    return min(years), max(years)
                if _STILL_STUDYING_RE.search(text):
                    return years[0], None
                return None, years[0]
    return None, None


# A leading date or date range on an education line: "Aug 2024 - Dec 2024 | ".
_LEADING_DATES_RE = re.compile(
    r"^[\s|,:\-\u2013\u2014]*(?:[A-Za-z]{3,9}\s*)?(?:19|20)\d{2}"
    r"(?:\s*[-\u2013\u2014to]+\s*(?:(?:[A-Za-z]{3,9}\s*)?(?:19|20)\d{2}|present|current|now))?"
    r"[\s|,:\-\u2013\u2014]*",
    re.I,
)


def _degree_from_text(entry: Any, source_text: Optional[str]) -> Optional[str]:
    """The qualification's name, taken off the CV line that names the school.

    A model handed a line it cannot parse sometimes returns the institution and
    nothing else, leaving a nameless qualification on the profile. What sits
    between the dates and the institution on that line is the name - "Study
    Exchange" - and it is the candidate's own wording, not a guess.
    """
    if (entry.degree or "").strip() or not source_text:
        return None
    institution = (entry.institution or "").strip()
    if len(institution) < 4:
        return None

    for line in source_text.splitlines():
        at = line.lower().find(institution.lower())
        if at <= 0:
            continue
        before = line[:at]
        # Right-hand side of any "|" separator, then the dates off the front.
        before = before.split("|")[-1]
        before = _LEADING_DATES_RE.sub("", before).strip(" ,;:-|\u2013\u2014")
        if 3 <= len(before) <= 120 and not _YEAR_RE.search(before):
            return before
    return None


def _institution_is_part_of_degree(institution: str, degree: Optional[str]) -> bool:
    """True when the "institution" is an acronym out of the programme's own name.

    "CEMS Master in International Management" names no school, and filing CEMS
    as one puts a fact on the profile the CV does not carry. Only an acronym
    already written inside its own degree is dropped, so the words stay on the
    profile either way - in the degree, where the document put them.
    """
    name = (institution or "").strip()
    if not degree or not name or len(name) > 10 or not name.isupper():
        return False
    return re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", degree, re.I) is not None


def _build_education_rows(extraction: CVExtraction, source_text: Optional[str] = None) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for index, entry in enumerate(extraction.education):
        degree = strip_html(entry.degree)[:200] or _degree_from_text(entry, source_text)
        level, canonical, rank = normalize_degree(degree)
        start_year, graduation_year = entry.start_year, entry.graduation_year
        if _lone_year_is_graduation(entry, source_text):
            start_year, graduation_year = None, entry.start_year
        elif not start_year and not graduation_year:
            start_year, graduation_year = _years_from_text(entry, source_text)
        institution = strip_html(entry.institution)[:300] or None
        if institution and _institution_is_part_of_degree(institution, degree):
            institution = None
        rows.append(
            {
                "degree": degree or None,
                "degree_normalized": canonical or None,
                "qualification_level": level,
                "level_rank": rank,
                "specialization": extract_specialization(degree, entry.specialization),
                "institution": institution,
                "location": strip_html(entry.location)[:200] or None,
                "start_year": start_year,
                "graduation_year": graduation_year,
                "grade": strip_html(entry.grade)[:80] or None,
                "evidence": strip_html(entry.evidence)[:1000] or None,
                "order_index": index,
            }
        )
    return rows
