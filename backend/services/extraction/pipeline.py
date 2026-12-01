"""CV extraction pipeline.

    file -> parse -> injection defence -> LLM -> validate -> normalise -> persist

Every number the recruiter sees is computed here in Python. The LLM's own
``total_experience_years`` is kept as a *claim* for the data-quality check and
never used as the authoritative figure.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError
from rapidfuzz import fuzz
from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session, selectinload

from backend.core.config import get_settings
from backend.core.logging_config import get_logger, redact
from backend.core.security import neutralise_injection, strip_html
from backend.models.entities import (
    AuditLog,
    Candidate,
    CandidateAttribute,
    Certification,
    DataQualityFlag,
    Education,
    Employment,
    RemovedFile,
    Skill,
    SourceDocument,
    SourceEvidence,
)
from backend.prompts import candidate_summary as summary_prompt
from backend.prompts import cv_extraction as cv_prompt
from backend.schemas.cv import CV_JSON_SCHEMA, CVExtraction
from backend.services.cv_parser.base import ParseResult, ParserError
from backend.services.cv_parser.classify import classify_document
from backend.services.cv_parser.dispatcher import file_hash, parse_file, text_fingerprint
from backend.services.llm.base import LLMError
from backend.services.llm.factory import structured_call
from backend.services.extraction.review import review_extraction
from backend.services.normalization.dates import (
    _MONTHS,
    compute_experience,
    current_month_index,
    parse_date_token,
    parse_period,
    relevant_intervals,
    stored_interval,
    to_iso,
    to_month_index,
    total_months,
)
from backend.services.normalization.education import (
    extract_specialization,
    highest_education,
    normalize_degree,
)
from backend.services.normalization.seniority import infer_seniority, seniority_from_title
from backend.services.normalization.skills import (
    concrete_skills_in_text,
    is_generic_fragment,
    languages_listed_in_text,
    looks_like_prose,
    normalize_skill,
    normalize_skill_with_category,
    redundant_variant_names,
    skill_appears_in_text,
    skills_in_parentheses,
    split_language_level,
    skills_listed_in_text,
    split_compound_skill,
    unsupported_skills_in_text,
)
from backend.services.normalization.validators import (
    QualityFlag,
    check_candidate_quality,
    normalize_phone,
    validate_email,
    validate_url,
)

logger = get_logger(__name__)


class ExtractionError(RuntimeError):
    """The CV could not be turned into a candidate record."""

    def __init__(self, message: str, stage: str = "unknown") -> None:
        super().__init__(message)
        self.stage = stage


@dataclass
class ExtractionOutcome:
    candidate_id: Optional[int] = None
    candidate_code: Optional[str] = None
    status: str = "success"
    stage: str = "complete"
    error: Optional[str] = None
    model: Optional[str] = None
    attempts: int = 0
    duration_ms: int = 0
    warnings: List[str] = field(default_factory=list)
    was_duplicate_of: Optional[str] = None


def next_candidate_code(session: Session) -> str:
    """Allocate the next CAND-000NN code, never one a removed candidate had.

    Codes used to follow the row id, which SQLite reuses once the newest row is
    deleted: the next CV would have taken over a removed person's code, and
    with it their exports and notes. The highest code ever issued, removed ones
    included (they stay in the audit log), sets the next one.
    """
    def number(code: Any) -> Any:
        return cast(func.substr(code, 6), Integer)

    current = session.execute(select(func.max(number(Candidate.candidate_code)))).scalar() or 0
    removed = session.execute(
        select(func.max(number(func.json_extract(AuditLog.detail, "$.candidate_code"))))
        .where(AuditLog.entity_type == "candidate", AuditLog.action == "removed")
    ).scalar() or 0
    return f"CAND-{max(current, removed) + 1:05d}"


# ---------------------------------------------------------------------------
# Stage 1: read the document
# ---------------------------------------------------------------------------

def load_document(path: Path) -> Tuple[ParseResult, str, List[str]]:
    """Parse a file and defang any instruction-shaped content it carries."""
    try:
        parsed = parse_file(path)
    except ParserError as exc:
        raise ExtractionError(str(exc), stage="parse") from exc
    except Exception as exc:
        raise ExtractionError(f"Unexpected parser failure: {exc}", stage="parse") from exc

    if not parsed.is_usable:
        detail = "; ".join(parsed.warnings) if parsed.warnings else ""
        raise ExtractionError(
            f"Only {parsed.char_count} characters of text could be read from this file. "
            f"It may be a scan needing OCR, or an empty document. {detail}".strip(),
            stage="parse",
        )

    safe_text, injection_flags = neutralise_injection(parsed.text)
    if injection_flags:
        logger.warning(
            "%s contains instruction-like content; it was neutralised before the model saw it (%d pattern(s)).",
            path.name,
            len(injection_flags),
        )
    return parsed, safe_text, injection_flags


# ---------------------------------------------------------------------------
# Stage 2: LLM extraction
# ---------------------------------------------------------------------------

def input_char_budget(settings: Any) -> int:
    """Characters of CV text that fit the context window beside the prompt and the reply.

    Assumes about three characters per token, which is conservative for CV text,
    and about 1,000 tokens of instructions. Past this the model server drops
    part of the input without saying so, so the text is cut here instead, where
    a warning can be recorded.
    """
    room_tokens = settings.context_length - settings.max_output_tokens - 1000
    return max(2000, min(settings.max_input_chars, room_tokens * 3))


def extract_structured(text: str, filename: str) -> Tuple[CVExtraction, Dict[str, Any]]:
    """Send CV text to the local model and return validated facts."""
    settings = get_settings().llm
    budget = input_char_budget(settings)
    truncated = text[:budget]
    truncated_note = len(text) > budget

    logger.debug("Extracting %s (%s)", filename, redact(truncated))

    try:
        result = structured_call(
            cv_prompt.build_messages(truncated, filename),
            CVExtraction,
            CV_JSON_SCHEMA,
            schema_name="cv_extraction",
        )
    except LLMError as exc:
        raise ExtractionError(str(exc), stage="llm") from exc

    extraction: CVExtraction = result.data
    if not extraction.has_minimum_content():
        raise ExtractionError(
            "The model returned a valid but empty result: no name, contact, employment, education or skills.",
            stage="validate",
        )

    # A section that came back doubtful - no roles under an experience heading,
    # roles without dates, a missing education section - is read again on its
    # own, with reasoning on. A CV that looks sound costs one call, as before.
    extraction, review_notes = review_extraction(extraction, truncated, filename)

    meta = {
        "model": result.model,
        "attempts": result.attempts,
        "duration_ms": result.duration_ms,
        "used_json_schema": result.used_json_schema,
        "repaired": result.repaired,
        "warnings": list(result.warnings) + review_notes,
        "reviewed_sections": len(review_notes),
    }
    if truncated_note:
        meta["warnings"].append(
            f"CV text was truncated to {budget} characters for the model's context window; "
            "roles listed after that point are missing. Raise the context length in Settings to include them."
        )
    # A list that comes back exactly full was probably cut short, and what was
    # cut is invisible on the profile unless it is said out loud.
    for field, what, consequence in (
        ("experience", "roles", "the others are not counted in total experience"),
        ("education", "qualifications", "the others are missing from the profile"),
        ("certifications", "certifications", "the others are missing from the profile"),
    ):
        cap = CV_JSON_SCHEMA["properties"][field]["maxItems"]
        if len(getattr(extraction, field)) >= cap:
            meta["warnings"].append(
                f"The model returned the maximum of {cap} {what}. If the CV lists more, "
                f"{consequence}; check this section against the CV."
            )
    return extraction, meta


# ---------------------------------------------------------------------------
# Stage 3: normalise into database rows
# ---------------------------------------------------------------------------

_PRESENT_MARKER_RE = re.compile(
    r"\b(present|current(?:ly)?|to\s*date|till\s*date|ongoing|now|heute|aktuell|derzeit|présent|"
    r"aujourd'hui|en\s+cours|actualidad|presente|actualmente|atual|atualmente|oggi|in\s+corso|heden)\b",
    re.I,
)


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
            if opened or _PRESENT_MARKER_RE.search(tail) or _SINCE_BEFORE_RE.search(head):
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


def _ends_after_today(end_raw: Optional[str]) -> bool:
    """True when the CV's end date has not arrived yet.

    Fixed-term work is written with the date it finishes - "Sep 2026 - Dec
    2026" - and read in November that is a job the candidate holds, not one
    they have left. The months counted still stop at today; what this settles
    is that the profile shows the role as current.
    """
    parsed = parse_date_token(end_raw, is_end=True) if (end_raw or "").strip() else None
    return bool(parsed and to_month_index(parsed) > current_month_index())


def _dates_run_backwards(start_raw: Optional[str], end_raw: Optional[str]) -> bool:
    """True when a role's end date is written before its start date."""
    if not start_raw or not end_raw:
        return False
    start, end = parse_date_token(start_raw), parse_date_token(end_raw, is_end=True)
    if not start or not end:
        return False
    return to_month_index(end) < to_month_index(start)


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
        _squash(value)
        for entry in entries
        for value in (entry.job_title, entry.company)
        if value and len(value) > 3
    ]

    def is_header(line: str) -> bool:
        if _BULLET_RE.match(line):
            return False
        if _ROLE_DATES_RE.search(line) and len(line) < 120:
            return True
        flat = _squash(line)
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
                _squash(" ".join(p for p in (entry.job_title, entry.company) if p)),
                _squash(block["header"]),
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
        backwards = _dates_run_backwards(entry.start_date, entry.end_date)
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
                    fuzz.token_set_ratio(_squash(line), _squash(other)) >= 90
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
                "is_current": bool(entry.is_current) or _ends_after_today(entry.end_date),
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
_ONGOING_END = "(?:" + _PRESENT_MARKER_RE.pattern[3:-3] + "|date)"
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


_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
# Wording that makes a lone year the start of a degree rather than its end.
_STUDY_START_RE = re.compile(
    r"\b(?:since|from|start(?:ed|ing)?(?:\s+in)?|commenced|enrolled(?:\s+in)?|seit|depuis|desde)\s*:?\s+"
    r"(?:[^\W\d_]+\.?\s+)?(?:19|20)\d{2}\b|\b(?:pursuing|in\s+progress)\b",
    re.I,
)


def _squash(text: str) -> str:
    return " ".join(text.lower().split())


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
    lines = [_squash(line) for line in source_text.splitlines()]
    for anchor in (entry.degree, entry.institution):
        anchor = _squash(anchor or "")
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
                and not _PRESENT_MARKER_RE.search(together)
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

    lines = [_squash(line) for line in source_text.splitlines()]
    for anchor_text in (entry.degree, entry.institution):
        needle = _squash(anchor_text or "")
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


def _build_skill_rows(
    extraction: CVExtraction, source_text: Optional[str] = None
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Canonicalise skills, drop spelling duplicates, and verify each against the CV.

    Returns ``(rows, unverified)``. A skill the model produced that appears
    nowhere in the source document is discarded rather than stored: skills carry
    the largest single weight in the ATS score, so an invented one would inflate
    a candidate's ranking. The discarded names are reported for review.

    A word lifted out of a sentence - "screened", "actionable" - passes that
    check, since it really is in the document, and is dropped on its shape
    instead. Nothing is reported for those: they were never a skill to lose.
    """
    seen: set[str] = set()
    rows: List[Dict[str, Any]] = []
    unverified: List[str] = []

    # How well a language is spoken belongs beside it, not inside its name:
    # stored as "English - Native" it matched no vacancy asking for English.
    levels: Dict[str, str] = {}

    def without_level(raw: str) -> str:
        name, level = split_language_level(raw)
        if level:
            levels[name.lower()] = level
        return name

    pairs = [
        (part, declared_category)
        for raw, declared_category in extraction.skills.all_pairs()
        for part in split_compound_skill(without_level(raw))
    ]
    # "CRM (Salesforce)" names two things; cleaning keeps only the first.
    pairs += [
        (inside, None)
        for raw, _ in extraction.skills.all_pairs()
        for inside in skills_in_parentheses(raw)
    ]
    # The CV's own languages section, which a model fills unreliably.
    for name, level in languages_listed_in_text(source_text):
        if level:
            levels.setdefault(name.lower(), level)
        pairs.append((name, "languages"))
    # The CV's own skills list: a word the candidate put there is a claim, however
    # it is spelt, so it is never dropped as prose below.
    listed = [part for item in skills_listed_in_text(source_text) for part in split_compound_skill(item)]
    claimed = {strip_html(item).strip().lower() for item in listed}
    pairs += [(part, None) for part in listed]
    # Tools named only in the experience bullets. Last, so that a skill already
    # worded by the model or by the CV's own list keeps the evidence recorded
    # beside it: the first spelling to arrive is the one stored.
    pairs += concrete_skills_in_text(source_text)
    # Markup comes off here, where every source meets: a CV can carry
    # "<iframe ...>" as literal text in its own skills list as readily as a
    # model can return it. Both the canonical name and the wording recorded
    # beside it are derived from `raw`, so one strip covers the pair.
    pairs = [(strip_html(raw), declared_category) for raw, declared_category in pairs]
    for raw, declared_category in pairs:
        canonical, category, recognised = normalize_skill_with_category(raw, declared_category)
        if not canonical:
            continue
        if not recognised and looks_like_prose(canonical) and not (
            raw.strip().lower() in claimed or canonical.lower() in claimed
        ):
            continue
        key = canonical.lower()
        if key in seen:
            continue
        seen.add(key)

        if source_text and not skill_appears_in_text(canonical, raw, source_text):
            unverified.append(canonical)
            continue

        rows.append(
            {
                "name": canonical,
                "name_normalized": key,
                "category": category,
                "proficiency": levels.get(key) if category == "languages" else None,
                # The exact wording used on the CV, so the recruiter can trace it.
                "evidence": raw if raw.strip().lower() != canonical.lower() else None,
                "recognised": recognised,
            }
        )

    # A generic word left behind by a split is not a skill of its own once the
    # phrase it came from is on the profile too.
    names = [row["name"] for row in rows]
    rows = [row for row in rows if not is_generic_fragment(row["name"], names)]

    # The same skill twice, once said more fully: "Business Case" beside the
    # "Business Case Modeling" the CV also lists.
    redundant = {
        name.lower()
        for name in redundant_variant_names(
            [(row["name"], bool(row["recognised"])) for row in rows]
        )
    }
    rows = [row for row in rows if row["name"].lower() not in redundant]
    return rows, unverified


def _facts_not_in_text(
    employment_rows: List[Dict[str, Any]],
    education_rows: List[Dict[str, Any]],
    source_text: Optional[str],
) -> List[str]:
    """Employers, job titles and institutions that appear nowhere in the CV.

    Skills have been checked against the document for a while; these three
    carry as much weight on a profile and are just as easy for a small model to
    invent or to blend together ("Northgate Analytics" out of two employers).
    Nothing is thrown away here - a role is too valuable to drop on a spelling -
    but the recruiter is told which facts the document does not support.
    """
    if not source_text:
        return []

    folded = _fold(source_text)
    missing: List[str] = []
    seen: set = set()

    def check(value: Optional[str], label: str) -> None:
        if not value or len(value.strip()) < 3:
            return
        key = value.strip().lower()
        if key in seen:
            return
        seen.add(key)
        target = _fold(value)
        if target in folded:
            return
        # Tolerant of a missing accent or a dropped letter, strict about a name
        # the document simply does not carry.
        if fuzz.partial_ratio(target, folded) >= 90:
            return
        missing.append(f"{label}: {value.strip()}")

    for row in employment_rows:
        check(row.get("company"), "employer")
        check(row.get("job_title"), "job title")
    for row in education_rows:
        check(row.get("institution"), "institution")
    return missing


_TEXT_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_TEXT_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")


def _contact_from_text(source_text: Optional[str]) -> Tuple[List[str], List[str]]:
    """The e-mail addresses and phone numbers the document itself carries."""
    if not source_text:
        return [], []
    head = source_text[:4000]
    emails = [e for e in (validate_email(m) for m in _TEXT_EMAIL_RE.findall(head)) if e]
    phones = [p for p in (normalize_phone(m) for m in _TEXT_PHONE_RE.findall(head)) if p]
    return emails, phones


def _settle_contact(
    model_value: Optional[str], found: List[str], normalise=lambda v: v
) -> Tuple[Optional[str], Optional[str]]:
    """Reconcile a contact detail with what the document says.

    Returns ``(value, correction)``. The document wins: a model that drops a
    letter from an address gives a recruiter a bounced e-mail, and the address
    is sitting right there in the text. The model's value is kept only when the
    document offers nothing to check it against.
    """
    cleaned = normalise(model_value) if model_value else None
    if not found:
        return cleaned, None
    if cleaned and cleaned.lower() in {f.lower() for f in found}:
        return cleaned, None
    if not cleaned:
        return found[0], None
    # Close to one in the document: the model mistyped it.
    best = max(found, key=lambda f: fuzz.ratio(f.lower(), cleaned.lower()))
    if fuzz.ratio(best.lower(), cleaned.lower()) >= 70:
        return best, f"{cleaned} -> {best}"
    return found[0], f"{cleaned} -> {found[0]}"


_NAME_TOKEN_RE = re.compile(r"[^\W\d_]+(?:['’.\-][^\W\d_]+)*\.?")


def _fold(text: str) -> str:
    """Lower case without accents, so "Maria" is closest to "María", not to "Mario"."""
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _name_as_written(name: Optional[str], source_text: Optional[str]) -> Optional[str]:
    """The candidate's name spelled as the CV spells it.

    Models occasionally drop or swap a letter ("Alekandra" for "ALEKSANDRA"),
    and a misspelt name breaks search, duplicate detection and the shortlist.
    A name found verbatim in the CV is kept. Otherwise the opening lines, where
    a CV names its owner, are searched for a sequence of the same number of
    words that differs by no more than a typo, and the CV's spelling is used.
    """
    if not name or not source_text:
        return name
    if " ".join(name.lower().split()) in " ".join(source_text.lower().split()):
        return name
    from rapidfuzz import fuzz

    size = len(name.split())
    best_score, best = 0.0, None
    for line in source_text.splitlines()[:15]:
        tokens = _NAME_TOKEN_RE.findall(line)
        for start in range(len(tokens) - size + 1):
            candidate = " ".join(tokens[start:start + size])
            score = fuzz.ratio(_fold(candidate), _fold(name))
            if score > best_score:
                best_score, best = score, candidate
    return best if best and best_score >= 85 else name


def _display_name(name: Optional[str]) -> Optional[str]:
    """ "EMMA LINDQVIST" as "Emma Lindqvist", so capitalised headings list like other names.

    Only a name written entirely in capitals changes; "KIM Min-jun" or "McDonald"
    keep the writer's own capitalisation.
    """
    if not name or not name.isupper():
        return name
    words = re.sub(r"[^\W\d_]+", lambda m: m.group(0).capitalize(), name.lower()).split(" ")
    return " ".join(
        word.lower() if index and word.lower() in _NAME_PARTICLES else word for index, word in enumerate(words)
    )


_NAME_PARTICLES = frozenset(
    {"de", "del", "della", "la", "le", "van", "von", "der", "den", "da", "di", "du", "dos", "das"}
)


def _pick_current_role(
    employment_rows: List[Dict[str, Any]], extraction: CVExtraction
) -> Tuple[Optional[str], Optional[str]]:
    """Determine the current title and employer from the dated history.

    The model's own answer is used only when the employment rows are silent.
    """
    current = [r for r in employment_rows if r.get("is_current")]
    if current:
        chosen = current[0]
        return chosen.get("job_title"), chosen.get("company")

    dated = [r for r in employment_rows if r.get("end_date")]
    if dated:
        chosen = max(dated, key=lambda r: str(r.get("end_date")))
        return chosen.get("job_title"), chosen.get("company")

    if employment_rows:
        first = employment_rows[0]
        return first.get("job_title"), first.get("company")

    return extraction.professional.current_job_title, extraction.professional.current_company


_NUMBER_WORDS = {
    1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine",
    10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
    17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty", 25: "twenty-five", 30: "thirty",
}
_YEARS_UNIT = r"\s*(?:\+|plus)?\s*-?\s*(?:years?|yrs?|jahre|jahren|ans|años|anos|anni|jaar|jaren)\b"


def _stated_years(claim: Optional[float], source_text: Optional[str]) -> Optional[float]:
    """The model's experience figure, kept only when the CV states that many years.

    Models return a figure the CV never gives (a CV with no summary came back as
    "2 years" against 9.75 years of dated roles), which raised a false
    mismatch warning and, for a CV without dates, would have become its total.
    """
    if claim is None or not source_text:
        return claim
    if float(claim).is_integer():
        number = int(claim)
        forms = [rf"{number}(?:[.,]0)?"] + ([_NUMBER_WORDS[number]] if number in _NUMBER_WORDS else [])
    else:
        forms = [f"{claim:g}".replace(".", "[.,]")]
    pattern = rf"(?<![\w.,-])(?:{'|'.join(forms)}){_YEARS_UNIT}"
    return claim if re.search(pattern, source_text, re.I) else None


def _relevant_experience(
    experience: Dict[str, Any], claimed: Optional[float], total: Optional[float]
) -> Optional[float]:
    """Years in the candidate's main field, never more than the total.

    Computed from the dates of the roles the model did not mark as outside that
    field. The model's own figure used to be stored as-is and often exceeded the
    computed total; it is now used only when no role has usable dates, capped
    at the total.
    """
    if experience["total_months"]:
        return experience["relevant_years"] or None
    if claimed is not None and total is not None:
        return min(claimed, total)
    return claimed


# ---------------------------------------------------------------------------
# Stage 4: persist
# ---------------------------------------------------------------------------

def persist_candidate(
    session: Session,
    *,
    document: SourceDocument,
    extraction: CVExtraction,
    meta: Dict[str, Any],
    injection_flags: List[str],
    existing: Optional[Candidate] = None,
) -> Tuple[Candidate, List[str]]:
    """Write (or overwrite) one candidate and its child rows."""
    settings = get_settings()
    warnings: List[str] = list(meta.get("warnings", []))

    employment_rows = _build_employment_rows(extraction, document.text_content)
    education_rows = _build_education_rows(extraction, document.text_content)
    skill_rows, unverified_skills = _build_skill_rows(extraction, document.text_content)

    experience = compute_experience(employment_rows)
    computed_years = experience["total_years"] or None
    stated_years = _stated_years(extraction.professional.total_experience_years, document.text_content)

    # Dates are evidence; a stated figure is a claim. Prefer the computation and
    # fall back to the claim only when no role carried usable dates.
    total_experience = computed_years if computed_years else stated_years
    relevant_experience = _relevant_experience(
        experience,
        _stated_years(extraction.professional.relevant_experience_years, document.text_content),
        total_experience,
    )

    current_title, current_company = _pick_current_role(employment_rows, extraction)
    seniority = infer_seniority(current_title, total_experience)

    top_education = highest_education(education_rows)
    # The document is the authority on how to reach the candidate.
    found_emails, found_phones = _contact_from_text(document.text_content)
    email, email_fix = _settle_contact(
        extraction.candidate.email, found_emails, validate_email
    )
    phone_normalized, phone_fix = _settle_contact(
        strip_html(extraction.candidate.phone)[:64] or None, found_phones, normalize_phone
    )
    phone_raw = strip_html(extraction.candidate.phone)[:64] or None
    if phone_fix:
        phone_raw = phone_normalized

    candidate = existing or Candidate(candidate_code=next_candidate_code(session))
    if existing is not None:
        _clear_children(session, existing)

    candidate.source_document_id = document.id
    candidate.name = _display_name(
        _name_as_written(strip_html(extraction.candidate.name)[:200], document.text_content)
    ) or None
    candidate.email = email
    candidate.phone = phone_raw
    candidate.phone_normalized = phone_normalized or normalize_phone(phone_raw)
    candidate.location = strip_html(extraction.candidate.location)[:200] or None
    candidate.linkedin = validate_url(extraction.candidate.linkedin, "linkedin")
    candidate.portfolio = validate_url(extraction.candidate.portfolio)
    candidate.website = validate_url(extraction.candidate.website)

    candidate.current_job_title = current_title
    candidate.current_company = current_company
    candidate.total_experience_years = total_experience
    candidate.computed_experience_years = computed_years
    candidate.relevant_experience_years = relevant_experience
    candidate.seniority_level = seniority
    candidate.career_progression = strip_html(extraction.professional.career_progression) or None
    candidate.professional_summary = strip_html(extraction.professional.professional_summary) or None
    candidate.notice_period = strip_html(extraction.professional.notice_period)[:80] or None

    if top_education:
        candidate.highest_qualification = top_education.get("qualification_level")
        candidate.highest_degree = top_education.get("degree")
        candidate.highest_specialization = top_education.get("specialization")
        candidate.highest_institution = top_education.get("institution")
        candidate.graduation_year = top_education.get("graduation_year")
        candidate.education_rank = int(top_education.get("level_rank") or 0)
    else:
        candidate.highest_qualification = None
        candidate.education_rank = 0

    # Where each fact sits in the document, found in code; also the figure
    # behind the profile's confidence.
    located = _evidence_from_text(
        extraction, employment_rows, education_rows, document.text_content
    )

    candidate.processing_status = "success"
    candidate.extraction_model = meta.get("model")
    candidate.extraction_version = settings.extraction_version
    candidate.extraction_confidence = _mean_confidence(located)
    candidate.injection_flags = injection_flags
    candidate.raw_extraction = extraction.model_dump(mode="json")
    candidate.updated_at = datetime.now(timezone.utc)

    if candidate.id is None:
        session.add(candidate)
    session.flush()

    for row in education_rows:
        session.add(Education(candidate_id=candidate.id, **row))

    for row in employment_rows:
        # "dates_backwards" is for the quality flag above, not a column.
        session.add(Employment(candidate_id=candidate.id,
                               **{k: v for k, v in row.items() if k != "dates_backwards"}))

    for row in skill_rows:
        row.pop("recognised", None)
        session.add(Skill(candidate_id=candidate.id, **row))

    for entry in extraction.certifications:
        name = strip_html(entry.name)[:300]
        if not name:
            continue
        session.add(
            Certification(
                candidate_id=candidate.id,
                name=name,
                name_normalized=name.lower(),
                issuer=strip_html(entry.issuer)[:200] or None,
                year=entry.year,
                identifier=strip_html(entry.identifier)[:120] or None,
                evidence=strip_html(entry.evidence)[:1000] or None,
            )
        )

    _persist_attributes(session, candidate.id, extraction, employment_rows)

    for item in located[:60]:
        session.add(
            SourceEvidence(
                candidate_id=candidate.id,
                field=strip_html(item["field"])[:80],
                value=strip_html(item["value"])[:500] or None,
                evidence=strip_html(item["evidence"])[:1500] or None,
                confidence=item["confidence"],
                verified_in_text=_verify_evidence(item["evidence"], document.text_content),
            )
        )

    # A computed number is worth more to the recruiter than a claimed one, so
    # record how it was derived.
    if computed_years:
        session.add(
            SourceEvidence(
                candidate_id=candidate.id,
                field="total_experience_years_computed",
                value=f"{computed_years:g}",
                evidence=(
                    f"Calculated by merging {experience['dated_roles']} dated employment period(s) "
                    f"totalling {experience['total_months']} months. Overlapping roles counted once."
                ),
                confidence=0.95 if not experience["undated_roles"] else 0.75,
                verified_in_text=True,
            )
        )

    flags = check_candidate_quality(
        stated_experience=stated_years,
        computed_experience=computed_years,
        computed_span=experience["span_years"],
        employment_rows=employment_rows,
        education_rows=education_rows,
        email=email,
        raw_email=extraction.candidate.email,
        phone=candidate.phone_normalized,
        name=candidate.name,
        skills_count=len(skill_rows),
        undated_roles=int(experience["undated_roles"]),
        gap_months=int(experience["gap_months"]),
    )
    if injection_flags:
        flags.append(
            QualityFlag(
                "prompt_injection_attempt",
                "warning",
                (
                    f"This CV contains {len(injection_flags)} passage(s) written to influence an automated "
                    "screener. They were removed before analysis. Review the original document."
                ),
                "document",
            )
        )
    if unverified_skills:
        flags.append(
            QualityFlag(
                "unverified_skills_removed",
                "warning",
                (
                    f"The model produced {len(unverified_skills)} skill(s) that do not appear anywhere in "
                    f"the CV text, so they were discarded rather than scored: "
                    f"{', '.join(unverified_skills[:12])}"
                    + (f" and {len(unverified_skills) - 12} more." if len(unverified_skills) > 12 else ".")
                    + " Consider a larger local model if this happens often."
                ),
                "skills",
            )
        )
    missing_facts = _facts_not_in_text(employment_rows, education_rows, document.text_content)
    if missing_facts:
        flags.append(
            QualityFlag(
                "facts_not_in_text",
                "warning",
                (
                    f"{len(missing_facts)} detail(s) on this profile appear nowhere in the CV text, "
                    "so check them against the document before using them: "
                    f"{'; '.join(missing_facts[:8])}"
                    + (f" and {len(missing_facts) - 8} more." if len(missing_facts) > 8 else ".")
                ),
                "employment",
            )
        )

    backwards = [
        row for row in employment_rows if row.get("dates_backwards")
    ]
    if backwards:
        named = ", ".join(
            f"{row.get('job_title') or 'a role'} at {row.get('company') or 'an employer'} "
            f"({row.get('start_date_raw')} to {row.get('end_date_raw')})"
            for row in backwards[:3]
        )
        flags.append(
            QualityFlag(
                "dates_run_backwards",
                "warning",
                (
                    f"{len(backwards)} role(s) have an end date before the start date, which is "
                    f"usually a typo on the CV: {named}. The months were counted as if the dates "
                    "were the other way round; check them before trusting the experience total."
                ),
                "employment",
            )
        )

    corrections = [fix for fix in (email_fix, phone_fix) if fix]
    if corrections:
        flags.append(
            QualityFlag(
                "contact_taken_from_the_document",
                "info",
                (
                    "The model's version of a contact detail did not match the CV, so the "
                    f"document's own wording was kept: {'; '.join(corrections)}."
                ),
                "contact",
            )
        )

    for flag in flags:
        session.add(DataQualityFlag(candidate_id=candidate.id, **flag.to_dict()))

    warnings.extend(f.message for f in flags if f.severity == "warning")
    return candidate, warnings


def _clear_children(session: Session, candidate: Candidate) -> None:
    """Remove derived rows before a reprocess so nothing is duplicated."""
    for model in (Education, Employment, Skill, Certification, CandidateAttribute, SourceEvidence, DataQualityFlag):
        session.query(model).filter(model.candidate_id == candidate.id).delete(synchronize_session=False)
    session.flush()


def refresh_relevant_experience(session: Session) -> List[int]:
    """Re-derive stored candidates' relevant experience from their saved dates.

    Earlier versions stored the model's own relevant-experience figure, which
    was often higher than the total. Each role is counted over the same months
    it was counted with at extraction, so the result agrees with the stored
    total. No CV is re-read and no model is called; running it twice changes
    nothing. Returns the ids of candidates whose figure changed.
    """
    candidates = session.execute(
        select(Candidate)
        .options(selectinload(Candidate.employment))
        .where(Candidate.processing_status == "success")
    ).scalars().all()

    changed: List[int] = []
    for candidate in candidates:
        # Stored flags get the same corrections as a CV read today.
        roles = [
            {"job_title": role.job_title, "company": role.company, "is_relevant": role.is_relevant}
            for role in candidate.employment
        ]
        _restore_same_job_at_another_level(roles)
        _demote_odd_job_buckets(roles)
        for role, row in zip(candidate.employment, roles):
            if role.is_relevant is not row["is_relevant"]:
                role.is_relevant = row["is_relevant"]

        flagged = []
        for role in candidate.employment:
            interval = stored_interval(role.start_date, role.duration_months)
            if interval:
                flagged.append((interval[0], interval[1], role.is_relevant))

        current = candidate.relevant_experience_years
        if flagged:
            months = total_months(relevant_intervals(flagged))
            value = round(months / 12.0, 2) if months else None
        elif current is not None and candidate.total_experience_years is not None:
            value = min(current, candidate.total_experience_years)
        else:
            value = current

        if value != current:
            candidate.relevant_experience_years = value
            changed.append(candidate.id)

    session.flush()
    return changed


def refresh_skill_categories(session: Session) -> int:
    """Re-file stored skills into today's categories. Returns how many moved.

    The canonical table is authoritative, so a skill it recognises is filed
    where it says. Everything else keeps the category the reading gave it,
    unless that category is "technical" - the old catch-all, which carries no
    opinion - in which case the wording decides. Guessing from the wording
    alone is what must not happen here: it reads "English - Native" as business
    knowledge, and this runs at every launch, so it would undo a category the
    model had right every time the application started.

    Only the category is touched: the name and the wording the CV used stay as
    they were read. No CV is re-read and no model is called, and running it
    twice changes nothing.
    """
    skills = session.execute(select(Skill)).scalars().all()
    # (candidate, normalised name, category) is unique, so a move must not land
    # on a row that is already there.
    taken = {(s.candidate_id, s.name_normalized, s.category) for s in skills}

    moved = 0
    for skill in skills:
        canonical, category, recognised = normalize_skill(skill.name)
        if not category or category == skill.category:
            continue
        if not recognised and skill.category != "technical":
            continue
        target = (skill.candidate_id, skill.name_normalized, category)
        if target in taken:
            continue
        taken.discard((skill.candidate_id, skill.name_normalized, skill.category))
        taken.add(target)
        skill.category = category
        moved += 1

    if moved:
        session.flush()
    return moved


def fill_profile_gaps(session: Session) -> Dict[str, int]:
    """Apply today's date and qualification rules to profiles already stored.

    Three gaps, all answered by the document already held: a role whose end
    date has not arrived yet is marked current, a qualification with no name
    takes the one printed on its CV line, and a qualification whose only year
    was filed as its start gets it moved to graduation where the CV means that.

    Only empty or demonstrably wrong fields are touched - nothing a reading
    settled is overwritten - and no CV is re-read. Running it twice changes
    nothing the second time.
    """
    changes = {"roles_now_current": 0, "degrees_named": 0, "years_moved": 0}

    for candidate in session.execute(select(Candidate)).scalars().all():
        document = candidate.source_document
        text = document.text_content if document is not None else None

        for role in candidate.employment:
            if role.is_current or not _ends_after_today(role.end_date_raw):
                continue
            role.is_current = True
            changes["roles_now_current"] += 1

        for degree in candidate.education:
            if not (degree.degree or "").strip():
                found = _degree_from_text(degree, text)
                if found:
                    level, canonical, rank = normalize_degree(found)
                    degree.degree = found[:200]
                    degree.degree_normalized = canonical or None
                    degree.qualification_level = level
                    degree.level_rank = rank
                    changes["degrees_named"] += 1
            if degree.graduation_year is None and _lone_year_is_graduation(degree, text):
                degree.graduation_year, degree.start_year = degree.start_year, None
                changes["years_moved"] += 1

    session.flush()
    return changes


def rederive_skills(session: Session) -> Dict[str, Any]:
    """Read every stored profile's skills again out of the text already held.

    Skills are the one part of an extraction that needs no model to rebuild:
    they come from what the model listed, from the CV's own skills list and
    from the document text, and all three of those are stored. So a rule that
    improves - a heading the list scanner now stops at, a word it no longer
    mistakes for a skill - reaches profiles read months ago in seconds, where
    re-reading a CV costs the better part of an hour.

    Nothing else on a profile is touched, a candidate whose stored reading
    cannot be rebuilt is left exactly as it was, and running it twice changes
    nothing the second time. Scores are computed from skills, so a caller that
    keeps scores should recalculate them afterwards; ``changed`` holds the ids
    of the candidates whose skills moved, which is what to recalculate.
    """
    changes: Dict[str, Any] = {
        "changed": [], "profiles_changed": 0, "removed": 0, "added": 0,
        "refiled": 0, "levelled": 0, "left_alone": 0,
    }

    for candidate in session.execute(select(Candidate)).scalars().all():
        document = candidate.source_document
        payload = candidate.raw_extraction
        if document is None or not isinstance(payload, dict):
            changes["left_alone"] += 1
            continue
        try:
            extraction = CVExtraction.model_validate(payload)
        except ValidationError:
            changes["left_alone"] += 1
            continue

        rows, _ = _build_skill_rows(extraction, document.text_content)
        # Queried, not read off the relationship: sessions here keep their
        # objects after a commit, so the collection can still hold rows an
        # earlier pass deleted.
        stored = list(
            session.execute(select(Skill).where(Skill.candidate_id == candidate.id)).scalars()
        )
        if stored and not rows:
            # A reading that now yields nothing points at a parsing problem,
            # not at a candidate without a single skill.
            changes["left_alone"] += 1
            continue

        wanted = {row["name_normalized"]: row for row in rows}
        kept: set[str] = set()
        removed = added = refiled = levelled = 0

        for skill in stored:
            row = wanted.get(skill.name_normalized)
            if row is None or skill.name_normalized in kept:
                session.delete(skill)
                removed += 1
                continue
            kept.add(skill.name_normalized)
            if skill.category != row["category"]:
                skill.category = row["category"]
                refiled += 1
            # A language's level is derived too, so a row read before the level
            # was kept apart gets it now.
            if row.get("proficiency") and skill.proficiency != row["proficiency"]:
                skill.proficiency = row["proficiency"]
                levelled += 1

        for key, row in wanted.items():
            if key in kept:
                continue
            session.add(
                Skill(
                    candidate_id=candidate.id,
                    **{k: v for k, v in row.items() if k != "recognised"},
                )
            )
            added += 1

        if removed or added or refiled or levelled:
            changes["changed"].append(candidate.id)
            changes["profiles_changed"] += 1
            changes["removed"] += removed
            changes["added"] += added
            changes["refiled"] += refiled
            changes["levelled"] += levelled

    session.flush()
    return changes


def _persist_attributes(
    session: Session,
    candidate_id: int,
    extraction: CVExtraction,
    employment_rows: List[Dict[str, Any]],
) -> None:
    industries = list(extraction.professional.industries)
    for row in employment_rows:
        industry = row.get("industry")
        if industry and industry not in industries:
            industries.append(industry)

    groups = (
        ("industry", industries),
        ("strength", extraction.strengths),
        ("gap", extraction.potential_gaps),
        ("achievement", extraction.achievements),
    )
    for kind, values in groups:
        for index, value in enumerate(values[:40]):
            cleaned = strip_html(value)
            if not cleaned:
                continue
            session.add(
                CandidateAttribute(
                    candidate_id=candidate_id,
                    kind=kind,
                    value=cleaned[:2000],
                    value_normalized=cleaned.lower()[:200],
                    order_index=index,
                )
            )


def _mean_confidence(located: List[Dict[str, Any]]) -> Optional[float]:
    """How much of the profile was traced to a line of the CV."""
    values = [item["confidence"] for item in located if item.get("confidence") is not None]
    return round(sum(values) / len(values), 3) if values else None


def _line_with(needle: Optional[str], lines: List[str]) -> Optional[str]:
    """The CV line that carries ``needle``, word for word or near enough."""
    wanted = _squash(needle or "")
    if len(wanted) < 3:
        return None
    for line in lines:
        if wanted in _squash(line):
            return line.strip()[:400]
    # A title the model tidied ("Snr Analyst" for "Senior Analyst") still has
    # a line behind it; fuzzy matching finds it without inventing one.
    best, score = None, 0.0
    for line in lines:
        if len(line.strip()) < 8:
            continue
        ratio = fuzz.partial_ratio(wanted, _squash(line))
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
            "confidence": 1.0 if _squash(needle or value) in _squash(line) else 0.85,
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


# ---------------------------------------------------------------------------
# Stage 5: optional AI summary
# ---------------------------------------------------------------------------

def verify_summary(summary: Optional[str], source_text: Optional[str]) -> Tuple[Optional[str], List[str]]:
    """Reject a model-written summary that names skills the CV does not contain.

    The summary prompt is given only extracted facts, but a small model will
    still add plausible-sounding tools. A recruiter reading "proficient in
    Tableau" about someone who never mentioned it is actively misled, so an
    unsupported summary is discarded rather than shown with a caveat.
    """
    if not summary or not source_text:
        return summary, []
    unsupported = unsupported_skills_in_text(summary, source_text)
    if unsupported:
        return None, unsupported
    return summary, []


def generate_summary_from_extraction(
    extraction: CVExtraction, source_text: Optional[str] = None
) -> Optional[str]:
    """Summarise straight from the validated extraction, before anything is saved.

    Used during batch processing so no database transaction is held open across
    the summary call.
    """
    employment_rows = _build_employment_rows(extraction, source_text)
    experience = compute_experience(employment_rows)
    current_title, current_company = _pick_current_role(employment_rows, extraction)

    by_category: Dict[str, List[str]] = {}
    for row in _build_skill_rows(extraction, source_text)[0]:
        by_category.setdefault(row["category"], []).append(row["name"])

    facts = {
        "current_job_title": current_title,
        "current_company": current_company,
        "total_experience_years": experience["total_years"]
        or _stated_years(extraction.professional.total_experience_years, source_text),
        "location": extraction.candidate.location,
        "skills_by_category": by_category,
        "employment": [
            {
                "company": row["company"],
                "job_title": row["job_title"],
                "start": row["start_date_raw"],
                "end": row["end_date_raw"] or ("Present" if row["is_current"] else None),
                "duration_months": row["duration_months"],
            }
            for row in employment_rows[:10]
        ],
        "education": [
            {
                "degree": row["degree"],
                "specialization": row["specialization"],
                "institution": row["institution"],
                "graduation_year": row["graduation_year"],
            }
            for row in _build_education_rows(extraction, source_text)[:5]
        ],
        "certifications": [c.name for c in extraction.certifications[:10] if c.name],
    }
    return _summarise(facts)


def generate_summary(session: Session, candidate: Candidate) -> Optional[str]:
    """Ask the model for a recruiter-facing summary of already-extracted facts."""
    return _summarise(summarisable_facts(session, candidate))


def _summarise(facts: Dict[str, Any]) -> Optional[str]:
    from backend.services.llm.factory import get_provider

    try:
        response = get_provider().generate(
            summary_prompt.build_summary_messages(facts), temperature=0.1, max_tokens=400
        )
    except LLMError as exc:
        # A missing summary is cosmetic; it must never fail the extraction.
        logger.info("Summary generation skipped: %s", exc)
        return None

    text = strip_html(response.text).strip()
    if not text:
        return None
    # Trim a preamble such as "Here is the summary:".
    for marker in ("Summary:", "summary:", "Professional summary:"):
        if text.startswith(marker):
            text = text[len(marker) :].strip()
    # A small model overshoots the word budget often; trim to a sentence end.
    text = summary_prompt.enforce_summary_length(text)
    return text[:2000]


def summarisable_facts(session: Session, candidate: Candidate) -> Dict[str, Any]:
    """Compact fact sheet passed to the summary and gap prompts."""
    skills = session.query(Skill).filter(Skill.candidate_id == candidate.id).all()
    employment = (
        session.query(Employment)
        .filter(Employment.candidate_id == candidate.id)
        .order_by(Employment.order_index)
        .all()
    )
    education = session.query(Education).filter(Education.candidate_id == candidate.id).all()
    certifications = session.query(Certification).filter(Certification.candidate_id == candidate.id).all()

    by_category: Dict[str, List[str]] = {}
    for skill in skills:
        by_category.setdefault(skill.category, []).append(skill.name)

    return {
        "current_job_title": candidate.current_job_title,
        "current_company": candidate.current_company,
        "total_experience_years": candidate.total_experience_years,
        "seniority_level": candidate.seniority_level,
        "location": candidate.location,
        "skills_by_category": by_category,
        "employment": [
            {
                "company": e.company,
                "job_title": e.job_title,
                "start": e.start_date_raw,
                "end": e.end_date_raw or ("Present" if e.is_current else None),
                "duration_months": e.duration_months,
            }
            for e in employment[:10]
        ],
        "education": [
            {
                "degree": e.degree,
                "specialization": e.specialization,
                "institution": e.institution,
                "graduation_year": e.graduation_year,
            }
            for e in education[:5]
        ],
        "certifications": [c.name for c in certifications[:10]],
    }


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def _process_cover_letter(
    session: Session,
    path: Path,
    parsed: ParseResult,
    digest: str,
    classification,
    started: float,
) -> ExtractionOutcome:
    """Store a cover letter and attach it to the candidate it belongs to."""
    from backend.services.extraction.cover_letters import (
        attach_to_candidate,
        match_candidate,
        read_cover_letter,
    )

    extraction, meta = read_cover_letter(parsed.text, path.name)
    document = register_document(session, path, parsed, digest, document_type="cover_letter")
    document.letter_extraction = {
        **extraction.model_dump(mode="json"),
        "position_source": meta.get("position_source"),
    }

    candidate, how = match_candidate(session, parsed.text, path.name, extraction, digest)

    outcome = ExtractionOutcome(
        status="cover_letter",
        stage="cover_letter",
        model=meta.get("model"),
        duration_ms=int((time.perf_counter() - started) * 1000),
    )

    if candidate is None:
        outcome.warnings.append(
            "This is a cover letter, but no candidate in the database matches it yet. "
            "It is attached by itself once that person's CV has been read."
        )
        logger.info("Cover letter %s did not match any candidate.", path.name)
        return outcome

    attach_to_candidate(session, candidate, document, extraction, meta)
    outcome.candidate_id = candidate.id
    outcome.candidate_code = candidate.candidate_code
    outcome.warnings.append(
        f"Cover letter attached to {candidate.candidate_code} (matched on {how})."
        + (f" Applying for: {extraction.position_applied}." if extraction.position_applied else "")
    )
    logger.info(
        "Cover letter %s attached to %s on %s (position: %s)",
        path.name, candidate.candidate_code, how, extraction.position_applied or "not stated",
    )
    return outcome


def register_document(
    session: Session,
    path: Path,
    parsed: ParseResult,
    digest: str,
    document_type: str = "cv",
) -> SourceDocument:
    """Create or update the source_documents row for this file."""
    document = session.execute(
        select(SourceDocument).where(SourceDocument.file_hash == digest)
    ).scalar_one_or_none()

    if document is None:
        document = SourceDocument(file_hash=digest, filename=path.name, original_path=str(path))
        session.add(document)

    document.filename = path.name
    document.original_path = str(path)
    document.file_size_bytes = path.stat().st_size
    document.file_type = path.suffix.lower().lstrip(".")
    document.page_count = parsed.page_count
    document.char_count = parsed.char_count
    document.extraction_method = parsed.method
    document.is_scanned = parsed.is_scanned
    document.parse_warnings = parsed.warnings
    document.text_content = parsed.text
    document.text_fingerprint = text_fingerprint(parsed.text)
    document.document_type = document_type
    session.flush()
    return document


def process_cv_file(
    session: Session,
    path: Path,
    *,
    force_reprocess: bool = False,
    generate_ai_summary: Optional[bool] = None,
) -> ExtractionOutcome:
    """Run the full pipeline for one file.

    Raises ``ExtractionError`` for a failure that belongs to this file alone; the
    batch runner catches it and moves on.
    """
    settings = get_settings()
    started = time.perf_counter()
    outcome = ExtractionOutcome()

    try:
        digest = file_hash(path)
    except OSError as exc:
        raise ExtractionError(f"File could not be read: {exc}", stage="read") from exc

    # A recruiter removed this CV; a folder run must not bring it back.
    removed = session.execute(
        select(RemovedFile).where(RemovedFile.file_hash == digest)
    ).scalar_one_or_none()
    if removed is not None:
        outcome.status = "skipped"
        outcome.stage = "removed"
        outcome.warnings.append(
            f"This CV was removed on {removed.removed_at:%d %b %Y}, so it was not read again. "
            "Upload it again to add it back."
        )
        outcome.duration_ms = int((time.perf_counter() - started) * 1000)
        return outcome

    existing_document = session.execute(
        select(SourceDocument).where(SourceDocument.file_hash == digest)
    ).scalar_one_or_none()

    existing_candidate: Optional[Candidate] = None
    if existing_document is not None:
        existing_candidate = session.execute(
            select(Candidate).where(Candidate.source_document_id == existing_document.id)
        ).scalar_one_or_none()
        # A cover letter already attached counts as known too: without this every
        # folder run read each letter with the model again, minutes apiece on a CPU.
        known = existing_candidate or session.execute(
            select(Candidate).where(Candidate.cover_letter_document_id == existing_document.id)
        ).scalars().first()
        if known is not None and not force_reprocess:
            # Identical bytes already extracted: skip the LLM call entirely.
            outcome.candidate_id = known.id
            outcome.candidate_code = known.candidate_code
            outcome.status = "skipped"
            outcome.stage = "duplicate"
            outcome.was_duplicate_of = known.candidate_code
            outcome.duration_ms = int((time.perf_counter() - started) * 1000)
            return outcome

    # Parsing and inference happen before any write. An LLM call can take
    # minutes on CPU-only hardware, and holding SQLite's write lock for that
    # long would block every other worker in the batch.
    parsed, safe_text, injection_flags = load_document(path)

    # A cover letter is evidence about a candidate, not a candidate. It takes a
    # different, much cheaper path.
    classification = classify_document(path.name, parsed.text)
    if classification.is_cover_letter:
        return _process_cover_letter(
            session, path, parsed, digest, classification, started
        )

    extraction, meta = extract_structured(safe_text, path.name)

    should_summarise = (
        settings.processing.generate_summary if generate_ai_summary is None else generate_ai_summary
    )
    summary_text: Optional[str] = None
    unsupported_summary: List[str] = []
    if should_summarise:
        summary_text = generate_summary_from_extraction(extraction, parsed.text)
        summary_text, unsupported_summary = verify_summary(summary_text, parsed.text)
        if unsupported_summary:
            logger.warning(
                "%s: discarded the generated summary because it named %d skill(s) absent from the CV.",
                path.name, len(unsupported_summary),
            )

    # Everything below is a short write transaction.
    document = register_document(session, path, parsed, digest)

    # Re-check inside the write transaction. Two workers can start on identical
    # files before either has committed, and without this both would create a
    # candidate for the same document.
    if existing_candidate is None:
        existing_candidate = session.execute(
            select(Candidate).where(Candidate.source_document_id == document.id)
        ).scalar_one_or_none()

    candidate, warnings = persist_candidate(
        session,
        document=document,
        extraction=extraction,
        meta=meta,
        injection_flags=injection_flags,
        existing=existing_candidate,
    )
    if summary_text:
        candidate.ai_summary = summary_text
    if unsupported_summary:
        session.add(
            DataQualityFlag(
                candidate_id=candidate.id,
                code="summary_discarded",
                severity="warning",
                message=(
                    "The generated summary was discarded because it named "
                    f"{len(unsupported_summary)} skill(s) that do not appear on the CV: "
                    f"{', '.join(unsupported_summary[:8])}. "
                    "The extracted facts below are unaffected. A larger local model produces "
                    "more reliable summaries."
                ),
                field="ai_summary",
            )
        )

    session.flush()

    outcome.candidate_id = candidate.id
    outcome.candidate_code = candidate.candidate_code
    outcome.status = "success"
    outcome.stage = "complete"
    outcome.model = meta.get("model")
    outcome.attempts = int(meta.get("attempts", 1))
    outcome.duration_ms = int((time.perf_counter() - started) * 1000)
    outcome.warnings = warnings + list(parsed.warnings)
    return outcome
