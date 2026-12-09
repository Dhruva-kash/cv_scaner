"""Job-description processing and score recalculation.

Recalculation never touches the LLM (requirement 9). Changing a job description
or the weights re-reads stored facts from SQLite and rescores in Python, which
is why a weight change on 5,000 candidates completes in seconds.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.core.security import strip_html
from backend.models.entities import (
    AuditLog,
    Candidate,
    CandidateAttribute,
    CandidateScore,
    Certification,
    JobDescription,
    JobRequirement,
    Skill,
)
from backend.prompts import jd_extraction as jd_prompt
from backend.schemas.jd import JD_JSON_SCHEMA, JDExtraction
from backend.services.ats.scoring import (
    CandidateFacts,
    JobFacts,
    ScoreResult,
    score_candidate,
)
from backend.services.llm.base import LLMError
from backend.services.llm.factory import structured_call
from backend.services.normalization.education import parse_requirement_level
from backend.services.normalization.skills import normalize_skill

logger = get_logger(__name__)


class JobExtractionError(RuntimeError):
    """The job description could not be turned into structured requirements."""


# A "skill" that is really a sentence never matches any candidate, so it would
# silently penalise the whole pool. These belong in education_requirements,
# which is scored on its own dimension.
_EDUCATION_PHRASE_RE = re.compile(
    r"\b(?:degree|bachelor|master|mba|phd|doctorate|diploma|graduate|qualification|"
    r"b\.?tech|b\.?sc|m\.?sc|b\.?e\b|university|college)\b",
    re.I,
)
# A certification is scored on its own dimension against the candidate's
# certifications, not against their skill list, so "AWS certification" filed as
# a skill would never match someone who genuinely holds it.
_CERTIFICATION_PHRASE_RE = re.compile(
    r"\b(?:certification|certificat(?:e|ed)|credential|accreditation|"
    r"cissp|pmp|cka|ccna|ccnp|aws\s+certified|azure\s+certified)\b",
    re.I,
)
_MAX_SKILL_WORDS = 6
_MAX_SKILL_CHARS = 60


def _split_requirement(value: str) -> Tuple[str, Optional[str]]:
    """Classify one extracted requirement.

    Returns ``(kind, cleaned)`` where kind is ``skill``, ``education``,
    ``certification`` or ``drop``. Keeps the recruiter's data honest when a
    small model files a sentence, a degree or a certification under skills.
    """
    cleaned = strip_html(value).strip(" .;,")
    if not cleaned:
        return "drop", None

    if _EDUCATION_PHRASE_RE.search(cleaned):
        return "education", cleaned[:200]
    if _CERTIFICATION_PHRASE_RE.search(cleaned):
        return "certification", cleaned[:200]

    looks_like_sentence = (
        len(cleaned) > _MAX_SKILL_CHARS or len(cleaned.split()) > _MAX_SKILL_WORDS
    )
    if looks_like_sentence:
        return "drop", cleaned[:200]
    return "skill", cleaned[:200]


# ---------------------------------------------------------------------------
# Job description extraction
# ---------------------------------------------------------------------------

def extract_job_description(text: str, title_hint: str = "") -> Tuple[JDExtraction, Dict[str, Any]]:
    """Run the JD through the local model and validate the result."""
    from backend.core.security import neutralise_injection

    settings = get_settings().llm
    safe_text, injection_flags = neutralise_injection(text)
    if injection_flags:
        logger.warning("The job description contained %d instruction-like passage(s).", len(injection_flags))

    try:
        result = structured_call(
            jd_prompt.build_messages(safe_text[: settings.max_input_chars], title_hint),
            JDExtraction,
            JD_JSON_SCHEMA,
            schema_name="jd_extraction",
        )
    except LLMError as exc:
        raise JobExtractionError(str(exc)) from exc

    return result.data, {
        "model": result.model,
        "attempts": result.attempts,
        "duration_ms": result.duration_ms,
        "injection_flags": injection_flags,
    }


def save_job_description(
    session: Session,
    *,
    name: str,
    raw_text: str,
    extraction: JDExtraction,
    model: Optional[str] = None,
    source_filename: Optional[str] = None,
    existing: Optional[JobDescription] = None,
    activate: bool = True,
) -> JobDescription:
    """Persist a job and its normalised requirement rows."""
    job = existing or JobDescription(name=name)
    job.name = strip_html(name)[:200] or "Untitled role"
    job.job_title = strip_html(extraction.job_title)[:200] or job.name
    job.seniority = extraction.seniority
    job.minimum_experience_years = extraction.minimum_experience_years
    job.maximum_experience_years = extraction.maximum_experience_years
    job.location = strip_html(extraction.location)[:200] or None
    job.employment_type = strip_html(extraction.employment_type)[:80] or None
    job.raw_text = raw_text
    job.responsibilities = [strip_html(r) for r in extraction.responsibilities][:40]
    job.education_requirements = [strip_html(e) for e in extraction.education_requirements][:10]
    job.industry_requirements = [strip_html(i) for i in extraction.industry_requirements][:15]
    job.minimum_education_rank = max(
        (parse_requirement_level(e) for e in extraction.education_requirements), default=0
    )
    job.source_filename = source_filename
    job.extraction_model = model

    if job.id is None:
        session.add(job)
    session.flush()

    session.execute(delete(JobRequirement).where(JobRequirement.job_id == job.id))

    seen: set[Tuple[str, str]] = set()
    groups: Sequence[Tuple[str, Iterable[str], float]] = (
        ("required_skill", extraction.required_skills, 1.0),
        ("preferred_skill", extraction.preferred_skills, get_settings().ats.preferred_skill_credit),
        ("certification", extraction.certifications, 1.0),
        ("industry", extraction.industry_requirements, 1.0),
        ("education", extraction.education_requirements, 1.0),
    )
    reclassified: List[str] = []

    for group_kind, values, group_weight in groups:
        kind, weight = group_kind, group_weight
        for value in values:
            cleaned = strip_html(value)[:200]
            if not cleaned:
                continue

            if kind.endswith("skill"):
                verdict, cleaned = _split_requirement(cleaned)
                if verdict == "drop" or not cleaned:
                    reclassified.append(f"dropped from skills: {value[:60]}")
                    continue
                if verdict == "education":
                    # Move it to the dimension that can actually score it.
                    reclassified.append(f"moved to education: {cleaned[:60]}")
                    kind, weight, category = "education", 1.0, None
                    extra = list(job.education_requirements or [])
                    if cleaned not in extra:
                        extra.append(cleaned)
                        job.education_requirements = extra
                        job.minimum_education_rank = max(
                            job.minimum_education_rank or 0, parse_requirement_level(cleaned)
                        )
                elif verdict == "certification":
                    reclassified.append(f"moved to certifications: {cleaned[:60]}")
                    # Keep a preferred certification at its preferred weight.
                    kind, category = "certification", None
                else:
                    canonical, category, _ = normalize_skill(cleaned)
                    cleaned = canonical or cleaned
            else:
                category = None

            key = (kind, cleaned.lower())
            if key in seen:
                continue
            seen.add(key)
            session.add(
                JobRequirement(
                    job_id=job.id,
                    kind=kind,
                    value=cleaned,
                    value_normalized=cleaned.lower(),
                    category=category,
                    weight=weight,
                )
            )
            # `kind` and `weight` may have been rebound above for one value.
            kind, weight = group_kind, group_weight

    if reclassified:
        logger.info(
            "Job '%s': %d requirement(s) reclassified by hygiene rules: %s",
            job.name, len(reclassified), "; ".join(reclassified[:5]),
        )

    if activate:
        set_active_job(session, job.id)

    session.add(
        AuditLog(
            entity_type="job_description",
            entity_id=job.id,
            action="saved",
            detail={
                "name": job.name,
                "required_skills": len(extraction.required_skills),
                "preferred_skills": len(extraction.preferred_skills),
                "minimum_experience_years": job.minimum_experience_years,
                "model": model,
            },
        )
    )
    session.flush()
    return job


def set_active_job(session: Session, job_id: int) -> None:
    """Exactly one job is active at a time; it drives the default ranking."""
    session.query(JobDescription).filter(JobDescription.id != job_id).update(
        {"is_active": False}, synchronize_session=False
    )
    session.query(JobDescription).filter(JobDescription.id == job_id).update(
        {"is_active": True}, synchronize_session=False
    )
    session.flush()


def get_active_job(session: Session) -> Optional[JobDescription]:
    return session.execute(
        select(JobDescription).where(JobDescription.is_active.is_(True))
    ).scalar_one_or_none()


# ---------------------------------------------------------------------------
# Fact assembly
# ---------------------------------------------------------------------------

def job_facts(session: Session, job: JobDescription) -> JobFacts:
    requirements = session.execute(
        select(JobRequirement).where(JobRequirement.job_id == job.id)
    ).scalars().all()

    by_kind: Dict[str, List[str]] = {}
    for requirement in requirements:
        by_kind.setdefault(requirement.kind, []).append(requirement.value)

    return JobFacts(
        job_id=job.id,
        required_skills=by_kind.get("required_skill", []),
        preferred_skills=by_kind.get("preferred_skill", []),
        minimum_experience_years=job.minimum_experience_years or 0.0,
        maximum_experience_years=job.maximum_experience_years,
        seniority=job.seniority,
        minimum_education_rank=job.minimum_education_rank or 0,
        education_requirements=list(job.education_requirements or []),
        industry_requirements=by_kind.get("industry", list(job.industry_requirements or [])),
        certifications=by_kind.get("certification", []),
        job_title=job.job_title,
    )


def candidate_facts(candidate: Candidate) -> CandidateFacts:
    """Project a candidate onto the fields the scorer is allowed to see.

    Name, email, phone, location and every other identifying attribute are
    deliberately not carried across.
    """
    return CandidateFacts(
        candidate_id=candidate.id,
        skills=[(s.name, s.category) for s in candidate.skills],
        total_experience_years=candidate.total_experience_years,
        relevant_experience_years=candidate.relevant_experience_years,
        seniority_level=candidate.seniority_level,
        education_rank=candidate.education_rank or 0,
        highest_qualification=candidate.highest_qualification,
        industries=[a.value for a in candidate.attributes if a.kind == "industry"],
        certifications=[c.name for c in candidate.certifications],
        job_titles=[e.job_title for e in candidate.employment if e.job_title],
    )


def _load_candidates(session: Session, candidate_ids: Optional[Sequence[int]] = None) -> List[Candidate]:
    statement = (
        select(Candidate)
        .options(
            selectinload(Candidate.skills),
            selectinload(Candidate.certifications),
            selectinload(Candidate.attributes),
            selectinload(Candidate.employment),
        )
        .where(Candidate.processing_status == "success")
    )
    if candidate_ids is not None:
        statement = statement.where(Candidate.id.in_(list(candidate_ids)))
    return list(session.execute(statement).scalars().all())


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def persist_score(session: Session, candidate_id: int, job_id: int, result: ScoreResult) -> CandidateScore:
    score = session.execute(
        select(CandidateScore).where(
            CandidateScore.candidate_id == candidate_id, CandidateScore.job_id == job_id
        )
    ).scalar_one_or_none()

    if score is None:
        score = CandidateScore(candidate_id=candidate_id, job_id=job_id)
        session.add(score)

    score.overall_score = result.overall
    score.skills_score = result.component_percentage("skills")
    score.experience_score = result.component_percentage("experience")
    score.seniority_score = result.component_percentage("seniority")
    score.education_score = result.component_percentage("education")
    score.industry_score = result.component_percentage("industry")
    score.certification_score = result.component_percentage("certifications")
    score.recommendation = result.recommendation
    score.matched_requirements = result.matched_requirements
    score.missing_requirements = result.missing_requirements
    score.additional_strengths = result.additional_strengths
    score.breakdown = result.to_breakdown()
    score.weights = result.weights
    score.engine_version = result.engine_version
    from backend.models.entities import utcnow

    score.computed_at = utcnow()
    return score


def score_all_candidates(
    session: Session,
    job: JobDescription,
    candidate_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Rescore candidates against ``job``. Pure Python; no LLM call."""
    started = time.perf_counter()
    facts = job_facts(session, job)
    candidates = _load_candidates(session, candidate_ids)
    settings = get_settings().ats

    scored = 0
    distribution = {"Strong Match": 0, "Recommended": 0, "Consider": 0, "Low Match": 0}
    for candidate in candidates:
        result = score_candidate(candidate_facts(candidate), facts, settings)
        persist_score(session, candidate.id, job.id, result)
        distribution[result.recommendation] = distribution.get(result.recommendation, 0) + 1
        scored += 1

    duration_ms = int((time.perf_counter() - started) * 1000)
    session.add(
        AuditLog(
            entity_type="job_description",
            entity_id=job.id,
            action="scored",
            detail={
                "candidates_scored": scored,
                "duration_ms": duration_ms,
                "weights": settings.weights.as_dict(),
                "thresholds": settings.thresholds.model_dump(),
                "distribution": distribution,
            },
        )
    )
    session.flush()

    logger.info("Scored %d candidate(s) against '%s' in %d ms", scored, job.name, duration_ms)
    return {
        "job_id": job.id,
        "job_name": job.name,
        "candidates_scored": scored,
        "duration_ms": duration_ms,
        "distribution": distribution,
    }


def rescore_everything(session: Session) -> List[Dict[str, Any]]:
    """Recalculate every job's scores, e.g. after the weights change."""
    jobs = list(session.execute(select(JobDescription)).scalars().all())
    return [score_all_candidates(session, job) for job in jobs]


def rescore_candidates(session: Session, candidate_ids: Sequence[int]) -> int:
    """Recalculate some candidates' scores against every job. Returns the job count."""
    jobs = list(session.execute(select(JobDescription)).scalars().all())
    for job in jobs:
        score_all_candidates(session, job, candidate_ids)
    return len(jobs)


def explain_score(session: Session, candidate_id: int, job_id: int) -> Optional[Dict[str, Any]]:
    """Return the stored audit trail for one candidate-job pair."""
    score = session.execute(
        select(CandidateScore).where(
            CandidateScore.candidate_id == candidate_id, CandidateScore.job_id == job_id
        )
    ).scalar_one_or_none()
    if score is None:
        return None

    return {
        "candidate_id": candidate_id,
        "job_id": job_id,
        "overall_score": score.overall_score,
        "recommendation": score.recommendation,
        "components": {
            "skills": score.skills_score,
            "experience": score.experience_score,
            "seniority": score.seniority_score,
            "education": score.education_score,
            "industry": score.industry_score,
            "certifications": score.certification_score,
        },
        "matched_requirements": score.matched_requirements or [],
        "missing_requirements": score.missing_requirements or [],
        "additional_strengths": score.additional_strengths or [],
        "weights": score.weights or {},
        "breakdown": score.breakdown or {},
        "engine_version": score.engine_version,
        "computed_at": score.computed_at.isoformat() if score.computed_at else None,
        "disclaimer": (
            "This score indicates how closely the CV matches the job description. "
            "It is a job-relevance indicator, not a hiring decision."
        ),
    }


def generate_gap_analysis(session: Session, candidate: Candidate, job: JobDescription) -> Optional[str]:
    """Optional qualitative fit narrative from the LLM (prompt 4)."""
    from backend.prompts.candidate_summary import build_gap_messages
    from backend.services.extraction.summaries import summarisable_facts
    from backend.services.llm.factory import get_provider

    explanation = explain_score(session, candidate.id, job.id)
    if explanation is None:
        return None

    matched = [str(m.get("requirement")) for m in explanation["matched_requirements"]]
    missing = [str(m.get("requirement")) for m in explanation["missing_requirements"]]
    facts = summarisable_facts(session, candidate)
    job_summary = {
        "job_title": job.job_title,
        "seniority": job.seniority,
        "minimum_experience_years": job.minimum_experience_years,
        "responsibilities": (job.responsibilities or [])[:8],
    }

    try:
        response = get_provider().generate(
            build_gap_messages(facts, job_summary, matched, missing), temperature=0.1, max_tokens=500
        )
    except LLMError as exc:
        logger.info("Gap analysis unavailable for %s: %s", candidate.candidate_code, exc)
        return None

    return strip_html(response.text).strip()[:2500] or None
