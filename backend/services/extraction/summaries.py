"""Stage 5: the optional AI summary.

The only prose a model writes that the recruiter reads. It is given extracted
facts alone, and what comes back is checked against the CV: a summary naming a
skill the document does not contain is rejected rather than shown.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.core.logging_config import get_logger
from backend.core.security import strip_html
from backend.models.entities import Candidate, Certification, Education, Employment, Skill
from backend.prompts import candidate_summary as summary_prompt
from backend.schemas.cv import CVExtraction
from backend.services.extraction.education_rows import _build_education_rows
from backend.services.extraction.employment_rows import _build_employment_rows
from backend.services.extraction.profile_fields import _pick_current_role, _stated_years
from backend.services.extraction.skill_rows import _build_skill_rows
from backend.services.llm.base import LLMError
from backend.services.normalization.dates import compute_experience
from backend.services.normalization.skills import unsupported_skills_in_text

logger = get_logger(__name__)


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
