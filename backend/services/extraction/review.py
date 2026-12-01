"""A second look at a CV that came back doubtful.

One pass over a whole CV asks a 14B model to fill nineteen arrays at once, and
when it slips it slips in recognisable ways: the employment section comes back
empty, roles arrive without dates, or an employer appears that the document
never mentions. Those are cheap to detect in code.

When one of them fires, the section concerned is read again on its own - a
short schema, the CV text, and reasoning switched on - and the result replaces
that section. A CV that passes the checks costs exactly one model call, as
before; a doubtful one costs one more, which is the point: the extra work goes
where the doubt is.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.prompts import cv_review
from backend.schemas.cv import CVExtraction
from backend.services.llm.base import LLMError

logger = get_logger(__name__)

# Headings that promise a section exists in the document.
_EXPERIENCE_HEADING_RE = re.compile(
    r"^\s*(?:work\s+experience|professional\s+experience|experience|employment(?:\s+history)?|"
    r"work\s+history|career\s+history|internships?|erfaring|arbeidserfaring|berufserfahrung)\s*:?\s*$",
    re.I | re.M,
)
_EDUCATION_HEADING_RE = re.compile(
    r"^\s*(?:education|qualifications|academic\s+background|utdanning|ausbildung|formation)"
    r"(?:\s+and\s+\w+)?\s*:?\s*$",
    re.I | re.M,
)
# "2019 - 2021", "June 2019 to May 2022", "03/2019 – present": a date range of
# the kind an employment section is built from.
_DATE_RANGE_RE = re.compile(
    r"(?:(?:19|20)\d{2}|\b[A-Z][a-z]{2,8}\s+(?:19|20)\d{2}|\b\d{1,2}[/.]\d{4})\s*"
    r"(?:-|–|—|to|until|till)\s*"
    r"(?:(?:19|20)\d{2}|\b[A-Z][a-z]{2,8}\s+(?:19|20)\d{2}|\b\d{1,2}[/.]\d{4}|present|current|now|ongoing)",
    re.I,
)


# The headings an experience section ends at, so the date ranges counted below
# are the ones a role could have been built from.
_NEXT_SECTION_RE = re.compile(
    r"^\s*(?:education|qualifications|academic\s+background|skills?|technical\s+skills|"
    r"competenc(?:ies|es)|languages?|certifications?|certificates?|courses?|training|"
    r"projects?|publications?|awards?|hono(?:u)?rs?|achievements?|activities|"
    r"volunteer(?:ing)?|interests|hobbies|references?|profile|summary|objective|contact|"
    r"personal\s+details|utdanning|ferdigheter|spr[aå]k|kurs|referanser|ausbildung|"
    r"kenntnisse|sprachen|formation|comp[eé]tences|langues)"
    r"(?:\s+[\w&/-]+){0,3}\s*:?\s*$",
    re.I | re.M,
)


def _experience_region(source_text: str) -> str:
    """The part of a CV its roles come from, from each experience heading on.

    Date ranges are counted to spot roles the model missed, and degrees carry
    date ranges of their own: three roles and three degrees look like six roles
    when the whole document is counted, which sent every CV for a second
    reading that found nothing. The count is taken inside the experience
    section instead - heading to the next section - and over the whole text
    only when the CV has no experience heading to go by.
    """
    headings = list(_EXPERIENCE_HEADING_RE.finditer(source_text))
    if not headings:
        return source_text

    regions = []
    for heading in headings:
        rest = source_text[heading.end():]
        following = _NEXT_SECTION_RE.search(rest)
        regions.append(rest[: following.start()] if following else rest)
    return "\n".join(regions)


def sections_in_doubt(extraction: CVExtraction, source_text: Optional[str]) -> Dict[str, str]:
    """Sections worth reading again, and why. Empty when the CV looks sound."""
    if not source_text:
        return {}

    doubts: Dict[str, str] = {}
    roles = list(extraction.experience)
    ranges = len(_DATE_RANGE_RE.findall(_experience_region(source_text)))

    if _EXPERIENCE_HEADING_RE.search(source_text) and not roles:
        doubts["experience"] = "the CV has an experience section but no roles were extracted"
    elif roles and ranges >= max(2, len(roles) + 2):
        doubts["experience"] = (
            f"the experience section carries {ranges} date ranges but only "
            f"{len(roles)} role(s) were extracted"
        )
    elif roles and ranges:
        # Only worth asking again when the section does carry dates: a CV that
        # prints "Dates not stated" against every role has nothing to recover,
        # and reading it twice spends a full pass confirming that.
        undated = sum(1 for role in roles if not (role.start_date or "").strip())
        if undated and undated >= len(roles) / 2:
            doubts["experience"] = f"{undated} of {len(roles)} roles came back without a start date"

    degrees = list(extraction.education)
    if _EDUCATION_HEADING_RE.search(source_text) and not degrees:
        doubts["education"] = "the CV has an education section but no qualification was extracted"

    return doubts


def review_extraction(
    extraction: CVExtraction, source_text: Optional[str], filename: str = ""
) -> Tuple[CVExtraction, List[str]]:
    """Read doubtful sections again and merge what comes back.

    Returns the extraction and a note per section reviewed. The first pass is
    kept whenever the second one comes back empty or unusable: a review may
    improve a section, never lose it.
    """
    settings = get_settings()
    if not getattr(settings.processing, "review_doubtful_sections", True):
        return extraction, []

    doubts = sections_in_doubt(extraction, source_text)
    if not doubts:
        return extraction, []

    notes: List[str] = []
    for section, reason in doubts.items():
        before = len(getattr(extraction, section))
        try:
            payload = _review_one(section, extraction, source_text or "", filename)
        except (LLMError, ValidationError) as exc:
            logger.info("Second look at the %s section of %s failed: %s", section, filename, exc)
            notes.append(
                f"The {section} section was read a second time because {reason}, but the "
                f"second attempt failed ({exc}). The first reading was kept."
            )
            continue

        if payload is None:
            notes.append(
                f"The {section} section was read a second time because {reason}; it came back "
                "empty, so the first reading was kept."
            )
            continue

        setattr(extraction, section, payload)
        after = len(payload)
        notes.append(
            f"The {section} section was read a second time because {reason}. "
            f"{before} entry(ies) became {after}."
        )
        logger.info(
            "Reviewed the %s section of %s (%s): %d -> %d entries", section, filename, reason, before, after
        )
    return extraction, notes


def _review_one(
    section: str, extraction: CVExtraction, cv_text: str, filename: str
) -> Optional[List[Any]]:
    """One review call, validated against the section's own model."""
    from backend.services.llm.json_utils import extract_json

    extracted = [entry.model_dump(mode="json") for entry in getattr(extraction, section)]
    messages = cv_review.build_messages(section, extracted, cv_text, filename)

    from backend.services.llm.factory import get_provider

    settings = get_settings().llm
    response = get_provider().generate_structured(
        messages,
        json_schema=cv_review.SECTION_SCHEMAS[section],
        schema_name=f"{section}_review",
        temperature=settings.temperature,
        max_tokens=settings.max_output_tokens,
        think=True,
    )
    data = extract_json(response.text)
    rows = data.get(section) if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return None

    # Validate through the real schema so a bad row is dropped, not stored.
    holder = CVExtraction.model_validate({section: rows})
    reviewed = getattr(holder, section)
    return list(reviewed) or None
