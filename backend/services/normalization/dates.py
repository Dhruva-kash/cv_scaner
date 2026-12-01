"""Date parsing and experience calculation.

This module is the reason the LLM is told not to compute experience. Total
experience is derived here by merging overlapping employment intervals, so two
concurrent roles do not double-count and a contractor with gaps is not credited
for time not worked (requirement 5).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

_MONTHS: Dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}
# CVs are copied "exactly as written", so month names arrive in other languages
# too. Only names that cannot be mistaken for an English word are listed.
_MONTHS.update({
    # German
    "januar": 1, "jänner": 1, "februar": 2, "märz": 3, "maerz": 3, "mär": 3, "mrz": 3, "mai": 5,
    "juni": 6, "juli": 7, "okt": 10, "oktober": 10, "dez": 12, "dezember": 12,
    # French
    "janv": 1, "janvier": 1, "févr": 2, "fevr": 2, "février": 2, "fevrier": 2, "mars": 3, "avr": 4,
    "avril": 4, "juin": 6, "juil": 7, "juillet": 7, "août": 8, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
    # Spanish and Portuguese
    "ene": 1, "enero": 1, "febrero": 2, "marzo": 3, "abr": 4, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11,
    "dic": 12, "diciembre": 12, "janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "maio": 5,
    "junho": 6, "julho": 7, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
    # Italian and Dutch
    "gennaio": 1, "febbraio": 2, "aprile": 4, "maggio": 5, "giugno": 6, "luglio": 7, "settembre": 9,
    "ottobre": 10, "dicembre": 12, "januari": 1, "februari": 2, "maart": 3, "mrt": 3, "mei": 5,
    "augustus": 8,
})

_PRESENT_RE = re.compile(
    r"\b(present|current(?:ly)?|now|to\s*date|till\s*date|ongoing|date|"
    r"heute|aktuell|derzeit|jetzt|présent|aujourd'hui|actuel(?:le)?|en\s+cours|"
    r"actualidad|presente|actual(?:mente)?|hoy|atual(?:mente)?|oggi|attuale|in\s+corso|heden)\b",
    re.I,
)

# "June 2019", "Jun 2019", "June, 2019", "März 2019"
_MONTH_YEAR_RE = re.compile(r"\b([^\W\d_]{3,10})\.?,?\s+((?:19|20)\d{2})\b")
# "2019-06", "2019/06", "2019.06" (common on Asian and some European CVs)
_ISO_RE = re.compile(r"\b((?:19|20)\d{2})[-/.](\d{1,2})(?:[-/.]\d{1,2})?\b")
# "06/2019", "6-2019", "03.2019"
_NUMERIC_MY_RE = re.compile(r"\b(\d{1,2})[/.-]((?:19|20)\d{2})\b")
# "01/06/2019" or "2019" alone
_DMY_RE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d{2})\b")
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")

_QUARTER_RE = re.compile(r"\bQ([1-4])\s*[',]?\s*((?:19|20)\d{2})\b", re.I)
_SEASON_RE = re.compile(r"\b(spring|summer|autumn|fall|winter)\s+((?:19|20)\d{2})\b", re.I)
_SEASON_MONTHS = {"spring": 3, "summer": 6, "autumn": 9, "fall": 9, "winter": 12}

# Two-digit years, tried only when no four-digit year is present and only when
# the whole token has this shape: "Jan'19", "Jan-19", "Jan 19", "06/19".
_MONTH_SHORT_YEAR_RE = re.compile(r"^([^\W\d_]{3,10})\.?\s*['’`-]?\s*(\d{2})$")
_NUMERIC_SHORT_YEAR_RE = re.compile(r"^(\d{1,2})[/-](\d{2})$")


def _expand_short_year(two_digits: int) -> int:
    """Read '19' as 2019, and a year beyond next year as the 1900s."""
    year = 2000 + two_digits
    return year if year <= date.today().year + 1 else 1900 + two_digits


def parse_date_token(raw: Optional[str], *, is_end: bool = False) -> Optional[Tuple[int, int]]:
    """Parse a CV date fragment into ``(year, month)``.

    Returns ``None`` when the text carries no usable date, so callers can leave
    the interval out of the calculation rather than assume one.
    """
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None

    if _PRESENT_RE.search(text):
        today = date.today()
        return today.year, today.month

    match = _MONTH_YEAR_RE.search(text)
    if match:
        month = _MONTHS.get(match.group(1).lower().rstrip("."))
        if month:
            return int(match.group(2)), month

    match = _ISO_RE.search(text)
    if match:
        month = int(match.group(2))
        if 1 <= month <= 12:
            return int(match.group(1)), month

    match = _DMY_RE.search(text)
    if match:
        first, second, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        # Ambiguous between DD/MM and MM/DD; take whichever component is a
        # legal month, preferring the second (day-first is the common CV style).
        month = second if 1 <= second <= 12 else (first if 1 <= first <= 12 else None)
        if month:
            return year, month

    match = _NUMERIC_MY_RE.search(text)
    if match:
        month = int(match.group(1))
        if 1 <= month <= 12:
            return int(match.group(2)), month

    match = _QUARTER_RE.search(text)
    if match:
        quarter = int(match.group(1))
        return int(match.group(2)), (quarter - 1) * 3 + 1

    match = _SEASON_RE.search(text)
    if match:
        return int(match.group(2)), _SEASON_MONTHS[match.group(1).lower()]

    match = _YEAR_RE.search(text)
    if match:
        year = int(match.group(1))
        # A bare year: assume the start of the year for a start date and the end
        # of it for an end date, which is the least-surprising reading.
        return year, (12 if is_end else 1)

    # Without these a role dated "Jan'19 - Mar'21" had no usable dates and was
    # left out of total experience altogether.
    match = _MONTH_SHORT_YEAR_RE.match(text)
    if match:
        month = _MONTHS.get(match.group(1).lower())
        if month:
            return _expand_short_year(int(match.group(2))), month

    match = _NUMERIC_SHORT_YEAR_RE.match(text)
    if match:
        month = int(match.group(1))
        if 1 <= month <= 12:
            return _expand_short_year(int(match.group(2))), month

    return None


def to_month_index(value: Tuple[int, int]) -> int:
    """Convert ``(year, month)`` to a monotonic month count for interval maths."""
    year, month = value
    return year * 12 + (month - 1)


def to_iso(value: Optional[Tuple[int, int]]) -> Optional[str]:
    if not value:
        return None
    return f"{value[0]:04d}-{value[1]:02d}"


def current_month_index() -> int:
    today = date.today()
    return to_month_index((today.year, today.month))


# The longest a single role can plausibly have lasted. Fifty-five years is
# already beyond a full career in one job, so anything past it is a misread
# date rather than a remarkable employee.
MAX_ROLE_MONTHS = 55 * 12


def parse_period(
    start_raw: Optional[str], end_raw: Optional[str], is_current: bool = False
) -> Tuple[Optional[int], Optional[int], Optional[int]]:
    """Return ``(start_index, end_index, duration_months)`` for one role.

    A period is only counted when the start is known. An unknown end on a role
    marked current runs to today; an unknown end otherwise is not extrapolated.
    """
    start = parse_date_token(start_raw, is_end=False)
    end = parse_date_token(end_raw, is_end=True)

    # Some CVs put the whole range in one field: "June 2019 - May 2022". Its
    # first half is the start even when the end field is also filled, or
    # "2019 - Present" would be read as starting today.
    pieces = _split_range(start_raw) if start_raw else None
    if pieces:
        start = parse_date_token(pieces[0], is_end=False)
        if not end:
            end = parse_date_token(pieces[1], is_end=True)
            if _PRESENT_RE.search(pieces[1]):
                is_current = True

    if start is None:
        return None, None, None

    start_index = to_month_index(start)
    now = current_month_index()

    if end is None:
        if is_current or (end_raw and _PRESENT_RE.search(str(end_raw))):
            end_index = now
        else:
            return start_index, None, None
    else:
        end_index = to_month_index(end)

    # A transposed pair is read in the order it was meant. "June 2021 - January
    # 2019" is a typing slip rather than a claim, and excluding it would
    # understate a real candidate; the profile names it either way, through the
    # dates_run_backwards flag, so nothing is added quietly. A swap that yields
    # something impossible is caught by the cap below.
    if end_index < start_index:
        start_index, end_index = end_index, start_index
    end_index = min(end_index, now)
    if end_index < start_index:
        return start_index, end_index, 0

    # Nobody has worked a single job for longer than this. A date read wrongly
    # from the page - "1905 - Present" gave a hundred and twenty-one years - is
    # excluded rather than counted, on the same reasoning.
    if (end_index - start_index) + 1 > MAX_ROLE_MONTHS:
        return start_index, end_index, None

    # Inclusive of both endpoint months, matching how CVs are read by people.
    return start_index, end_index, (end_index - start_index) + 1


# Spaced separators first, so the hyphen in "Jan-19 - Present" is not read as
# the range break; then bare separators for "2019-2021" and "June 2019-May 2022".
_SPACED_RANGE_SPLIT_RE = re.compile(r"\s+-\s+|\s*[–—]\s*|\s+(?:to|until|till)\s+", re.I)
_BARE_RANGE_SPLIT_RE = re.compile(r"\s*(?:-|–|—|\bto\b|\buntil\b)\s*", re.I)


def _split_range(text: str) -> Optional[Tuple[str, str]]:
    """Split a one-field range into its start and end, when both halves are dates.

    Requiring both halves to parse keeps a single date such as "2019-06" from
    being mistaken for a range.
    """
    for splitter in (_SPACED_RANGE_SPLIT_RE, _BARE_RANGE_SPLIT_RE):
        parts = [p.strip() for p in splitter.split(text) if p.strip()]
        if len(parts) < 2:
            continue
        if parse_date_token(parts[0]) and parse_date_token(parts[-1], is_end=True):
            return parts[0], parts[-1]
    return None


def merge_intervals(intervals: Sequence[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Merge overlapping or adjacent month intervals."""
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: List[Tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        # ``start <= last_end + 1`` joins back-to-back roles with no real gap.
        if start <= last_end + 1:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def total_months(intervals: Sequence[Tuple[int, int]]) -> int:
    return sum((end - start) + 1 for start, end in merge_intervals(intervals))


def relevant_intervals(
    intervals: Sequence[Tuple[int, int, Optional[bool]]],
) -> List[Tuple[int, int]]:
    """The intervals of roles that count as relevant experience.

    Each item is ``(start, end, is_relevant)``. A role counts unless it was
    explicitly marked as outside the candidate's field, so relevant experience
    is a subset of total experience and can never exceed it. If every role is
    marked that way the marks contradict each other (the candidate's own field
    has at least one role) and are ignored.
    """
    if intervals and all(flag is False for _, _, flag in intervals):
        return [(start, end) for start, end, _ in intervals]
    return [(start, end) for start, end, flag in intervals if flag is not False]


_ISO_MONTH_RE = re.compile(r"^((?:19|20)\d{2})-(\d{2})")


def stored_interval(
    start_iso: Optional[str], duration_months: Optional[int]
) -> Optional[Tuple[int, int]]:
    """The month interval a stored role was counted with when it was extracted."""
    if not start_iso or not duration_months or duration_months <= 0:
        return None
    match = _ISO_MONTH_RE.match(start_iso)
    if not match:
        return None
    start = to_month_index((int(match.group(1)), int(match.group(2))))
    return start, start + int(duration_months) - 1


def compute_experience(
    roles: Sequence[Dict[str, object]],
) -> Dict[str, object]:
    """Compute total and relevant experience from employment rows.

    ``roles`` items use the keys ``start_date``, ``end_date``, ``is_current`` and
    optionally ``is_relevant``. Overlapping roles are merged so concurrent
    positions are counted once.
    """
    intervals: List[Tuple[int, int]] = []
    flagged: List[Tuple[int, int, Optional[bool]]] = []
    anomalies: List[Dict[str, object]] = []
    dated_roles = 0
    undated_roles = 0
    per_role: List[Optional[int]] = []
    earliest: Optional[int] = None
    latest: Optional[int] = None

    for role in roles:
        start_index, end_index, duration = parse_period(
            role.get("start_date"),  # type: ignore[arg-type]
            role.get("end_date"),  # type: ignore[arg-type]
            bool(role.get("is_current")),
        )
        per_role.append(duration)
        if start_index is None or end_index is None or duration is None:
            undated_roles += 1
            # Both ends read but no usable duration means the span itself was
            # wrong, not missing. Recorded so the profile can say which role
            # was left out and why, rather than quietly showing less experience.
            if start_index is not None and end_index is not None:
                anomalies.append({
                    "kind": "reversed_dates" if end_index < start_index else "implausible_span",
                    "company": role.get("company"),
                    "job_title": role.get("job_title"),
                    "start_date": role.get("start_date"),
                    "end_date": role.get("end_date"),
                })
            continue
        dated_roles += 1
        if end_index < start_index:
            # Starts after today (an upcoming role or a typo): nothing worked yet.
            # Counting it would add a negative interval and shrink the total.
            continue
        intervals.append((start_index, end_index))
        flagged.append((start_index, end_index, role.get("is_relevant")))  # type: ignore[arg-type]
        earliest = start_index if earliest is None else min(earliest, start_index)
        latest = end_index if latest is None else max(latest, end_index)

    months = total_months(intervals)
    relevant = total_months(relevant_intervals(flagged))
    span_months = ((latest - earliest) + 1) if (earliest is not None and latest is not None) else 0

    return {
        "total_months": months,
        "total_years": round(months / 12.0, 2) if months else 0.0,
        "relevant_months": relevant,
        "relevant_years": round(relevant / 12.0, 2) if relevant else 0.0,
        "span_months": span_months,
        "span_years": round(span_months / 12.0, 2) if span_months else 0.0,
        "gap_months": max(0, span_months - months),
        "dated_roles": dated_roles,
        "undated_roles": undated_roles,
        "anomalies": anomalies,
        "role_durations": per_role,
        "merged_intervals": merge_intervals(intervals),
        "earliest_index": earliest,
        "latest_index": latest,
    }


def format_duration(months: Optional[int]) -> str:
    """Human-readable duration for the candidate detail page and Excel."""
    if months is None:
        return "Not stated"
    if months <= 0:
        return "Less than a month"
    years, remainder = divmod(int(months), 12)
    parts: List[str] = []
    if years:
        parts.append(f"{years} yr{'s' if years != 1 else ''}")
    if remainder:
        parts.append(f"{remainder} mo{'s' if remainder != 1 else ''}")
    return " ".join(parts) or "Less than a month"


def index_to_label(index: Optional[int]) -> str:
    if index is None:
        return ""
    year, month = divmod(index, 12)
    return f"{year:04d}-{month + 1:02d}"
