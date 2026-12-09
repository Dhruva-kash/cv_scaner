"""Trace each stored fact back to the line of the CV it came from.

A profile the recruiter cannot check against the document is worth little, so
every located fact keeps the line that carries it and a confidence for how
closely the two agree.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from rapidfuzz import fuzz

from backend.schemas.cv import CVExtraction
from backend.services.extraction.source_text import squash


def _mean_confidence(located: List[Dict[str, Any]]) -> Optional[float]:
    """How much of the profile was traced to a line of the CV."""
    values = [item["confidence"] for item in located if item.get("confidence") is not None]
    return round(sum(values) / len(values), 3) if values else None


def _line_with(needle: Optional[str], lines: List[str]) -> Optional[str]:
    """The CV line that carries ``needle``, word for word or near enough."""
    wanted = squash(needle or "")
    if len(wanted) < 3:
        return None
    for line in lines:
        if wanted in squash(line):
            return line.strip()[:400]
    # A title the model tidied ("Snr Analyst" for "Senior Analyst") still has
    # a line behind it; fuzzy matching finds it without inventing one.
    best, score = None, 0.0
    for line in lines:
        if len(line.strip()) < 8:
            continue
        ratio = fuzz.partial_ratio(wanted, squash(line))
        if ratio > score:
            best, score = line.strip()[:400], ratio
    return best if score >= 90 else None


def _evidence_from_text(
    extraction: CVExtraction,
    employment_rows: List[Dict[str, Any]],
    education_rows: List[Dict[str, Any]],
    source_text: Optional[str],
) -> List[Dict[str, Any]]:
    """Where each important fact sits in the CV, located rather than quoted.

    The model used to be asked for this and spent a fifth of its answer
    quoting the document back - minutes per CV on a laptop - and the quote had
    to be checked against the text anyway. Finding the line in code is exact,
    costs nothing, and covers every role and qualification instead of the few
    the model happened to mention.
    """
    if not source_text:
        return []

    lines = [line for line in source_text.splitlines() if line.strip()]
    rows: List[Dict[str, Any]] = []

    def add(field: str, value: Optional[str], needle: Optional[str]) -> None:
        if not (value or "").strip():
            return
        line = _line_with(needle or value, lines)
        if not line:
            return
        rows.append({
            "field": field,
            "value": str(value)[:500],
            "evidence": line,
            "confidence": 1.0 if squash(needle or value) in squash(line) else 0.85,
        })

    contact = extraction.candidate
    add("name", contact.name, contact.name)
    add("email", contact.email, contact.email)
    add("phone", contact.phone, contact.phone)

    current = next((row for row in employment_rows if row.get("is_current")), None)
    first = current or (employment_rows[0] if employment_rows else None)
    if first:
        add("current_job_title", first.get("job_title"), first.get("job_title"))
        add("current_company", first.get("company"), first.get("company"))

    for row in employment_rows[:12]:
        title, company = row.get("job_title"), row.get("company")
        label = " at ".join(part for part in (title, company) if part)
        add("employment", label, title or company)

    for row in education_rows[:8]:
        degree, institution = row.get("degree"), row.get("institution")
        label = ", ".join(part for part in (degree, institution) if part)
        add("education", label, degree or institution)

    return rows


def _verify_evidence(evidence: Optional[str], source_text: Optional[str]) -> Optional[bool]:
    """Check that a quoted fragment really appears in the CV.

    A model can fabricate a quotation as easily as a fact, so evidence is
    checked against the source and the answer shown to the recruiter.
    """
    if not evidence or not source_text:
        return None
    haystack = " ".join(source_text.lower().split())
    needle = " ".join(evidence.lower().split())
    if len(needle) < 12:
        return None
    if needle in haystack:
        return True
    # Paraphrased evidence is common and acceptable; require most content words
    # to be present before calling it unverified.
    words = [w for w in needle.split() if len(w) > 3]
    if not words:
        return None
    hits = sum(1 for w in words if w in haystack)
    return hits / len(words) >= 0.6
