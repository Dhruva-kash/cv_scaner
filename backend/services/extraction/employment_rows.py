"""Stage 3a: turn the model's roles into employment rows.

The hard part is not the roles the model found but the ones it half-found: a
role whose dates sit on the line above, a current role written "since 2020", a
bucket of odd jobs under one employer, the same job listed twice at two levels.
Each is recovered from the CV's own lines before the row is written.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from rapidfuzz import fuzz

from backend.core.security import strip_html
from backend.schemas.cv import CVExtraction
from backend.services.extraction.source_text import (
    PRESENT_MARKER_RE,
    dates_run_backwards,
    ends_after_today,
    squash,
)
from backend.services.normalization.dates import _MONTHS, parse_date_token, parse_period, to_iso
from backend.services.normalization.seniority import seniority_from_title


# "since March 2020", "seit 03/2020", "depuis 2019", "desde 2021": a start date
# with no end because the role is still going.
_SINCE_WORDS = r"(?:since|seit|depuis|desde|sinds|dal|a\s+partir\s+de)"
_SINCE_BEFORE_RE = re.compile(rf"\b{_SINCE_WORDS}\s*:?\s*$", re.I)
_SINCE_PREFIX_RE = re.compile(rf"^\s*{_SINCE_WORDS}\b", re.I)


def _infer_current_from_source(
    rows: List[Dict[str, Any]], source_text: Optional[str]
) -> List[str]:
    """Mark open-ended roles as current when the CV itself says so.

    A weak model often returns ``end_date: null`` without setting ``is_current``,
    which would silently drop years of experience. Rather than assume, this looks
    on the CV line carrying that role's start date for a present-marker after it,
    or a "since" word right before it. The evidence is recorded, so nothing is
    invented.
    """
    if not source_text:
        return []

    lines = source_text.splitlines()
    notes: List[str] = []

    for row in rows:
        if row.get("is_current") or row.get("end_date") or not row.get("start_date_raw"):
            continue

        token = str(row["start_date_raw"]).strip()
        if not token:
            continue
        opened = bool(_SINCE_PREFIX_RE.match(token))

        for line in lines:
            if token.lower() not in line.lower():
                continue
            # The start token must be followed by a present-marker on that line,
            # or directly preceded by "since", so "Left in June 2019" is not read
            # as an ongoing role.
            head, tail = line.lower().split(token.lower(), 1)
            if opened or PRESENT_MARKER_RE.search(tail) or _SINCE_BEFORE_RE.search(head):
                row["is_current"] = True
                row["evidence"] = (row.get("evidence") or "") + (
                    f" [Marked current from the CV line: {line.strip()[:160]}]"
                )
                notes.append(
                    f"'{row.get('job_title') or 'A role'}' was marked current based on the CV text."
                )
                break

    return notes


# Longer than a working life: a span this size came from a misread date, not
# from a job somebody held.
_IMPLAUSIBLE_SPAN_MONTHS = 50 * 12


_BULLET_RE = re.compile(r"^\s*[-\u2022\u00b7*\u2013\u2014\u25aa\u25cf>]\s+(.*\S)\s*$")
# "September 2020 - Present" on a line of its own: part of the header above it.
_DATE_ONLY_RE = re.compile(
    r"^[\s(|\[]*(?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2}\s*(?:-|\u2013|\u2014|to)\s*"
    r"(?:(?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2}|present|current|now|ongoing)[\s)|\]]*$",
    re.I,
)
_ROLE_DATES_RE = re.compile(
    r"(?:(?:19|20)\d{2}|[A-Z][a-z]{2,8}\s+(?:19|20)\d{2}|\d{1,2}/(?:19|20)\d{2})\s*"
    r"(?:-|\u2013|\u2014|to)\s*"
    r"(?:(?:19|20)\d{2}|[A-Z][a-z]{2,8}\s+(?:19|20)\d{2}|\d{1,2}/(?:19|20)\d{2}|present|current|now)",
    re.I,
)
_ACHIEVEMENT_PREFIX_RE = re.compile(r"^(?:achievement|impact|result|outcome)s?\s*[:\-\u2013]\s*", re.I)


# A line that ends without one of these was cut off, not finished.
_TERMINAL_PUNCTUATION = ".!?;:)"
# A bullet marker alone on its line, with the text on the next one.
_LONE_BULLET_RE = re.compile(r"^[-•·*–—▪●>]$")
# "Jun - Aug 2026": a month range carrying one year, which _DATE_ONLY_RE wants
# on both sides.
_MONTH_RANGE_RE = re.compile(
    r"^[\s(|\[]*[A-Za-z]{3,9}\.?\s*(?:-|–|—|to)\s*"
    r"(?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2}[\s)|\]]*$",
    re.I,
)


# An address block that drifted into the experience section: a two-column PDF
# interleaves them, and a contact line is nobody's responsibility.
_CONTACT_LINE_RE = re.compile(r"[\w.+-]+@[\w-]+\.\w+|(?:\+?\d[\s()\-]*){7,}")


def _is_section_heading(line: str) -> bool:
    """A heading in the document's own voice - "LEADERSHIP & EXTRACURRICULARS".

    The experience section does not always end where a known heading says it
    does, and without this the last role swallowed whatever followed it: a
    section title, the next entry's employer, even the candidate's own name
    off the top of a two-column page.
    """
    if not 4 <= len(line) <= 58:
        return False
    letters = [character for character in line if character.isalpha()]
    return len(letters) >= 4 and not any(character.islower() for character in letters)


def _has_content(lines: List[str]) -> bool:
    """True when these lines are a role's own text.

    A header is often stacked over several lines - "VARD Group", "Alesund,
    Norway", "Supply Chain Intern", "Jun - Aug 2026" - and each of those is
    too short to be a responsibility. Telling the two apart keeps a role's
    location from being filed as the only thing it did.
    """
    return any(len(line) > 30 for line in lines) and sum(len(line) for line in lines) >= 60


def _continues_line(
    previous: str, text: str, raw: str, last_raw: int, wrap_width: int, hard_wrapped: bool
) -> bool:
    """True when this line is the tail of the one above it.

    A PDF or DOCX converted to text keeps the layout's hard wrapping, so one
    bullet of a CV often arrives as two or three lines. Filing each as a bullet
    of its own left fragments on the profile - "utilities for automation and
    dataset administration." under a dash of its own - which reads as a broken
    read even though no words were lost.
    """
    if raw.startswith((" ", "\t")):
        # The layout itself says so: an indented line continues the one above.
        return True
    if not previous or previous[-1] in _TERMINAL_PUNCTUATION:
        # The line above finished its sentence, so this is something new.
        return False
    if text[:1].islower():
        # A bullet does not begin in lower case; a wrapped sentence does.
        return True
    # A capitalised tail ("BSc/MSc Deans overseeing 500+ students") counts only
    # where the line above was cut at the layout's wrap width, and only in a
    # document hard-wrapped throughout - so a CV that simply writes long
    # unpunctuated bullets keeps them apart.
    return hard_wrapped and last_raw >= wrap_width - 12


def _experience_blocks(region: str, entries: List[Any]) -> List[Dict[str, Any]]:
    """The experience section cut into one block per role: a header, then lines."""
    lines = [line for line in region.splitlines() if line.strip()]
    anchors = [
        squash(value)
        for entry in entries
        for value in (entry.job_title, entry.company)
        if value and len(value) > 3
    ]

    def is_header(line: str) -> bool:
        if _BULLET_RE.match(line):
            return False
        if _ROLE_DATES_RE.search(line) and len(line) < 120:
            return True
        flat = squash(line)
        return len(line) < 160 and any(anchor in flat for anchor in anchors)

    blocks: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    # Evidence of hard wrapping: several lines all stopping at the same width.
    wrap_width = max((len(line.rstrip()) for line in lines), default=0)
    hard_wrapped = wrap_width >= 60 and sum(
        1 for line in lines if len(line.rstrip()) >= wrap_width - 12
    ) >= 3
    pending_bullet = False
    for line in lines:
        stripped = line.strip()
        if _LONE_BULLET_RE.match(stripped):
            # A marker on a line of its own: whatever follows starts a bullet.
            pending_bullet = True
            continue
        dates_only = _DATE_ONLY_RE.match(stripped) or _MONTH_RANGE_RE.match(stripped)
        if dates_only and current is not None and not _has_content(current["lines"]):
            current["header"] = " ".join([current["header"], *current["lines"], stripped])
            current["lines"] = []
            continue
        if is_header(line):
            if current is not None and not _has_content(current["lines"]):
                # Four lines of one header, not four blocks. Without this a role
                # matched the block holding its location - token_set_ratio
                # scores a header of "VARD Group" at 100 against "Supply Chain
                # Intern VARD Group" - and its real bullets were left behind
                # under the next header.
                current["header"] = " ".join([current["header"], *current["lines"], stripped])
                current["lines"] = []
            else:
                current = {"header": stripped, "lines": [], "last_raw": 0}
                blocks.append(current)
            pending_bullet = False
            continue
        if current is None:
            continue
        if _is_section_heading(stripped):
            # A new section of the CV starts here, so the role above is done.
            current = None
            pending_bullet = False
            continue
        bullet = _BULLET_RE.match(line)
        text = bullet.group(1) if bullet else stripped
        if len(text) < 10 or _CONTACT_LINE_RE.search(text):
            continue
        unmarked = not bullet and not pending_bullet
        if unmarked and current["lines"] and _continues_line(
            current["lines"][-1], text, line, current["last_raw"], wrap_width, hard_wrapped
        ):
            current["lines"][-1] = f"{current['lines'][-1]} {text}"
        else:
            if unmarked and len(text.split()) < 4:
                # A label, not a responsibility: a project name, a column
                # heading, "Dates not stated". A real one carries a marker.
                continue
            current["lines"].append(text)
        current["last_raw"] = len(line.rstrip())
        pending_bullet = False
    return blocks


def _lines_per_role(extraction: CVExtraction, source_text: Optional[str]) -> Dict[int, List[str]]:
    """The CV's own lines for each role, by its position in the extraction.

    Asking the model to copy these back cost about a fifth of its answer, which
    on a CPU is minutes per CV, and the lines are already in the document. Each
    block is claimed by one role, strongest match first, so a short title does
    not take the lines belonging to a longer one that contains it ("Product
    Manager" inside "Senior Product Manager"). A role whose block cannot be
    found keeps whatever the model gave.
    """
    entries = list(extraction.experience)
    if not entries or not source_text:
        return {}

    from backend.services.extraction.review import _experience_region

    blocks = _experience_blocks(_experience_region(source_text), entries)
    if not blocks:
        return {}

    scored = [
        (
            fuzz.token_set_ratio(
                squash(" ".join(p for p in (entry.job_title, entry.company) if p)),
                squash(block["header"]),
            ),
            index,
            position,
        )
        for index, entry in enumerate(entries)
        for position, block in enumerate(blocks)
    ]

    found: Dict[int, List[str]] = {}
    taken: set = set()
    for score, index, position in sorted(scored, key=lambda row: (-row[0], row[1], row[2])):
        if score < 60 or index in found or position in taken:
            continue
        if not _has_content(blocks[position]["lines"]):
            # A role listed twice - once in a summary table - has an empty
            # block, and a stacked header leaves one holding nothing but a
            # city. Either way its real lines are under another header, and
            # the model's own answer is better than a location.
            continue
        found[index] = blocks[position]["lines"][:8]
        taken.add(position)
    return found


def _build_employment_rows(
    extraction: CVExtraction, source_text: Optional[str] = None
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    seen_roles: set = set()
    own_lines = _lines_per_role(extraction, source_text)
    for index, entry in enumerate(extraction.experience):
        # A model occasionally repeats a role; the total merges repeats anyway,
        # but the profile should list each job once.
        identity = tuple(
            (value or "").strip().lower()
            for value in (entry.company, entry.job_title, entry.start_date, entry.end_date)
        )
        if identity in seen_roles:
            continue
        seen_roles.add(identity)
        start_index, end_index, duration = parse_period(
            entry.start_date, entry.end_date, entry.is_current
        )
        # A range that runs backwards is a typo on the CV or a misread by the
        # model. The months are still counted - the dates are usually simply
        # transposed - but an implausible span is not, and either way the
        # recruiter is told rather than left with experience that grew by itself.
        backwards = dates_run_backwards(entry.start_date, entry.end_date)
        if backwards and duration and duration > _IMPLAUSIBLE_SPAN_MONTHS:
            # The dates stay on the profile as the CV wrote them, but the role
            # counts as undated: experience is recomputed from these, and half a
            # century from one misread year would swamp the real figure.
            duration = None
            start_index = end_index = None
        # The CV's own wording where it was found, the model's where it was not.
        # A line the CV marks as an achievement is filed as one.
        lines = own_lines.get(index) or []
        if lines:
            achievements = [
                _ACHIEVEMENT_PREFIX_RE.sub("", strip_html(line))
                for line in lines
                if _ACHIEVEMENT_PREFIX_RE.match(line)
            ]
            responsibilities = [
                strip_html(line) for line in lines if not _ACHIEVEMENT_PREFIX_RE.match(line)
            ]
            achievements = achievements or [strip_html(a) for a in entry.achievements][:25]
        else:
            responsibilities = [strip_html(r) for r in entry.responsibilities][:25]
            achievements = [strip_html(a) for a in entry.achievements][:25]

        # One line filed twice - once as the work, once as the win - reads as a
        # mistake on the profile. The model has always done this occasionally;
        # taking the CV's own lines as responsibilities made it likelier. The
        # responsibility is what stays, since that is the document's wording.
        if achievements and responsibilities:
            achievements = [
                line
                for line in achievements
                if not any(
                    fuzz.token_set_ratio(squash(line), squash(other)) >= 90
                    for other in responsibilities
                )
            ]

        rows.append(
            {
                "company": strip_html(entry.company)[:300] or None,
                "job_title": strip_html(entry.job_title)[:300] or None,
                "seniority_level": seniority_from_title(entry.job_title),
                "location": strip_html(entry.location)[:200] or None,
                "start_date_raw": entry.start_date,
                "end_date_raw": entry.end_date,
                "start_date": to_iso(_index_to_pair(start_index)),
                "end_date": to_iso(_index_to_pair(end_index)),
                "is_current": bool(entry.is_current) or ends_after_today(entry.end_date),
                "is_relevant": entry.is_relevant,
                "duration_months": duration,
                "responsibilities": responsibilities,
                "achievements": achievements,
                "industry": strip_html(entry.industry)[:120] or None,
                "evidence": strip_html(entry.evidence)[:1000] or None,
                "order_index": index,
                "dates_backwards": backwards,
            }
        )

    _recover_undated_roles(rows, source_text)

    # Re-derive durations for any role the source text proved is still open.
    # end_date stays null for a current role; compute_experience runs it to today.
    if _infer_current_from_source(rows, source_text):
        for row in rows:
            if row["is_current"] and row["duration_months"] is None:
                _, _, duration = parse_period(row["start_date_raw"], None, True)
                row["duration_months"] = duration

    _restore_same_job_at_another_level(rows)
    _demote_odd_job_buckets(rows)
    return rows


# An employer field that names no employer: the entry collects odd jobs.
_ODD_JOB_EMPLOYER_RE = re.compile(r"^\s*(?:various|different|multiple|several|assorted|misc\w*)\b", re.I)
_TITLE_SPLIT_RE = re.compile(r"\s*[,/]\s*|\s+&\s+|\s+and\s+", re.I)


def _is_odd_job_bucket(row: Dict[str, Any]) -> bool:
    """One entry standing for several unrelated casual jobs."""
    if _ODD_JOB_EMPLOYER_RE.match(row.get("company") or ""):
        return True
    # "Mountain Guide, Mentor, Teacher, Coach" is four occupations, not one job.
    return len([p for p in _TITLE_SPLIT_RE.split(row.get("job_title") or "") if p.strip()]) >= 3


def _demote_odd_job_buckets(rows: List[Dict[str, Any]]) -> None:
    """Keep bundled casual work out of relevant experience.

    "Mountain Guide, Mentor, Teacher, Coach" at "Various Jobs", running for
    three years alongside a degree, counted as relevant and made relevant
    experience equal the total. Such an entry is only set aside when a real role
    remains relevant, so a candidate whose whole career is freelance keeps theirs.
    """
    buckets = [r for r in rows if r.get("is_relevant") is not False and _is_odd_job_bucket(r)]
    if not buckets:
        return
    bundled = {id(r) for r in buckets}
    if not any(r.get("is_relevant") is not False and id(r) not in bundled for r in rows):
        return
    for row in buckets:
        row["is_relevant"] = False


_MONTH_WORDS = "|".join(sorted((re.escape(month) for month in _MONTHS), key=len, reverse=True))
_DATE_TOKEN = (
    rf"(?:\b(?:{_MONTH_WORDS})\.?,?\s+(?:19|20)\d{{2}}|\b\d{{1,2}}[/.-](?:19|20)\d{{2}}"
    r"|\b(?:19|20)\d{2}[/.-]\d{1,2}\b|\b(?:19|20)\d{2}\b)"
)
# The present-marker words without their capturing group, plus the "date" of "to date".
_ONGOING_END = "(?:" + PRESENT_MARKER_RE.pattern[3:-3] + "|date)"
_RANGE_IN_LINE_RE = re.compile(
    rf"({_DATE_TOKEN})\s*(?:-|–|—|\bto\b|\buntil\b|\btill\b|\bbis\b)\s*({_DATE_TOKEN}|\b{_ONGOING_END}\b)",
    re.I,
)


def _recover_undated_roles(rows: List[Dict[str, Any]], source_text: Optional[str]) -> None:
    """Take a role's dates from its own CV line when the model left them out.

    "Barista, Espresso House, Gothenburg      2021 - 2024" came back with no
    dates, so four years dropped out of total experience. Only a line naming
    the role's employer (else its title), or the short line right after it, is
    used, and only when it holds exactly one date range that no other role
    already claims.
    """
    if not source_text:
        return
    lines = source_text.splitlines()
    # Other roles' start dates, both as written and as parsed ("Jan 2019" is "01/2019").
    claimed = {str(r["start_date_raw"]).strip().lower() for r in rows if r.get("start_date_raw")}
    claimed |= {r["start_date"] for r in rows if r.get("start_date")}
    for row in rows:
        if row.get("start_date_raw") or row.get("end_date_raw"):
            continue
        company = (row.get("company") or "").strip().lower()
        title = (row.get("job_title") or "").strip().lower()
        # A line naming both is surest; one employer can have several roles.
        tests = [lambda line: company in line and title in line] if len(company) >= 3 and len(title) >= 3 else []
        tests += [lambda line, anchor=anchor: anchor in line for anchor in (company, title) if len(anchor) >= 3]
        matching: List[int] = []
        for test in tests:
            matching += [i for i, line in enumerate(lines) if i not in matching and test(line.lower())]
        # The first matching line whose dates no other role has taken.
        for index in matching:
            nearby = lines[index:index + 1] + [line for line in lines[index + 1:index + 2] if len(line) <= 40]
            text = next((line for line in nearby if _RANGE_IN_LINE_RE.search(line)), "")
            ranges = _RANGE_IN_LINE_RE.findall(text)
            if len(ranges) != 1:
                continue
            start_raw, end_raw = (part.strip() for part in ranges[0])
            if start_raw.lower() in claimed or to_iso(parse_date_token(start_raw)) in claimed:
                continue
            ongoing = bool(re.fullmatch(_ONGOING_END, end_raw, re.I))
            start_index, end_index, duration = parse_period(start_raw, None if ongoing else end_raw, ongoing)
            if start_index is None:
                continue
            row.update(
                start_date_raw=start_raw,
                end_date_raw=None if ongoing else end_raw,
                is_current=ongoing or row.get("is_current"),
                start_date=to_iso(_index_to_pair(start_index)),
                end_date=to_iso(_index_to_pair(end_index)),
                duration_months=duration,
                evidence=(row.get("evidence") or "") + f" [Dates taken from the CV line: {text.strip()[:160]}]",
            )
            claimed |= {start_raw.lower(), row["start_date"]}
            break


# Words that change a job's level or terms but not what the job is.
_LEVEL_WORDS = frozenset({
    "junior", "jr", "senior", "sr", "lead", "principal", "staff", "chief", "head", "intern", "internship",
    "trainee", "apprentice", "graduate", "entry", "level", "ii", "iii", "iv", "part", "time", "full",
    "contract", "contractor", "freelance", "interim", "acting", "deputy", "of", "the", "and",
})


def _core_title(title: Optional[str]) -> frozenset:
    text = re.sub(r"\([^)]*\)", " ", (title or "").lower())
    return frozenset(w for w in re.findall(r"[^\W\d_]+", text) if len(w) >= 2 and w not in _LEVEL_WORDS)


def _restore_same_job_at_another_level(rows: List[Dict[str, Any]]) -> None:
    """Undo "outside the main field" for the same job held at another level.

    Models mark the earliest role as unrelated far too often: "UX Designer"
    before "Lead UX Designer" was counted outside a designer's field, cutting
    relevant experience by three years. Only an identical core title, or one
    whose two-plus words all appear in the other, is restored; anything less
    clear-cut stays the model's call.
    """
    reference = [
        core for core in (_core_title(r["job_title"]) for r in rows if r.get("is_relevant") is not False) if core
    ]
    for row in rows:
        if row.get("is_relevant") is not False:
            continue
        core = _core_title(row["job_title"])
        for other in reference:
            smaller, larger = sorted((core, other), key=len)
            if core and (core == other or (len(smaller) >= 2 and smaller < larger)):
                row["is_relevant"] = True
                break


def _index_to_pair(index: Optional[int]) -> Optional[Tuple[int, int]]:
    if index is None:
        return None
    year, month = divmod(index, 12)
    return year, month + 1
