"""Dashboard KPIs and chart data (requirements 26, 27, 28).

Every figure is computed in SQL over the filtered candidate set, so the dashboard
responds to the same filters as the candidate table.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.models.entities import (
    Candidate,
    CandidateAttribute,
    CandidateScore,
    Certification,
    DataQualityFlag,
    Education,
    JobDescription,
    ProcessingLog,
    Skill,
)
from backend.schemas.jd import SearchFilters
from backend.services.matching.search import build_query

EXPERIENCE_BANDS: Sequence[tuple[str, float, Optional[float]]] = (
    ("0-2 yrs", 0.0, 2.0),
    ("2-5 yrs", 2.0, 5.0),
    ("5-8 yrs", 5.0, 8.0),
    ("8-12 yrs", 8.0, 12.0),
    ("12+ yrs", 12.0, None),
)

SCORE_BANDS: Sequence[tuple[str, float, float]] = (
    ("90-100", 90.0, 100.01),
    ("80-89", 80.0, 90.0),
    ("70-79", 70.0, 80.0),
    ("60-69", 60.0, 70.0),
    ("Below 60", -0.01, 60.0),
)


def _scoped_ids(session: Session, filters: SearchFilters, job_id: Optional[int]) -> List[int]:
    statement: Select = build_query(session, filters, job_id=job_id).with_only_columns(Candidate.id)
    return list(session.execute(statement).scalars().all())


def _count_by(
    session: Session, column, candidate_ids: Sequence[int], model=None, extra_where=None, limit: int = 12
) -> List[Dict[str, Any]]:
    """Group-by count over the scoped candidates, largest bucket first."""
    if not candidate_ids:
        return []

    id_column = model.candidate_id if model is not None else Candidate.id
    statement = (
        select(column, func.count(func.distinct(id_column)).label("count"))
        .where(id_column.in_(candidate_ids), column.isnot(None), column != "")
    )
    if extra_where is not None:
        statement = statement.where(extra_where)
    statement = statement.group_by(column).order_by(func.count(func.distinct(id_column)).desc()).limit(limit)

    return [{"label": str(label), "count": count} for label, count in session.execute(statement)]


def dashboard(
    session: Session,
    filters: Optional[SearchFilters] = None,
    job_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Assemble every KPI and chart series the dashboard renders."""
    filters = filters or SearchFilters()
    settings = get_settings()
    candidate_ids = _scoped_ids(session, filters, job_id)
    total = len(candidate_ids)

    job = session.get(JobDescription, job_id) if job_id else None

    empty_series: List[Dict[str, Any]] = []
    if total == 0:
        return {
            "kpis": _empty_kpis(),
            "charts": {
                "score_distribution": empty_series,
                "experience_distribution": empty_series,
                "education_distribution": empty_series,
                "location_distribution": empty_series,
                "top_skills": empty_series,
                "job_title_distribution": empty_series,
                "industry_distribution": empty_series,
                "recommendation_distribution": empty_series,
                "processing_status": _processing_series(session),
                "status_distribution": empty_series,
            },
            "top_candidates": [],
            "job": _job_brief(job),
            "thresholds": settings.ats.thresholds.model_dump(),
            "weights": settings.ats.weights.as_dict(),
            "disclaimer": _DISCLAIMER,
        }

    # --- Experience -------------------------------------------------------
    experience_rows = session.execute(
        select(
            func.avg(Candidate.total_experience_years),
            func.min(Candidate.total_experience_years),
            func.max(Candidate.total_experience_years),
            func.count(Candidate.total_experience_years),
        ).where(Candidate.id.in_(candidate_ids))
    ).one()
    avg_experience, min_experience, max_experience, experience_count = experience_rows

    shortlisted = session.execute(
        select(func.count(Candidate.id)).where(
            Candidate.id.in_(candidate_ids), Candidate.is_shortlisted.is_(True)
        )
    ).scalar() or 0

    # --- Scores -----------------------------------------------------------
    score_stats = {"average": None, "max": None, "scored": 0}
    score_distribution: List[Dict[str, Any]] = []
    recommendation_distribution: List[Dict[str, Any]] = []
    band_counts = {"strong": 0, "recommended": 0, "consider": 0, "low": 0}
    top_candidates: List[Dict[str, Any]] = []

    if job_id is not None:
        average, maximum, scored = session.execute(
            select(
                func.avg(CandidateScore.overall_score),
                func.max(CandidateScore.overall_score),
                func.count(CandidateScore.id),
            ).where(CandidateScore.job_id == job_id, CandidateScore.candidate_id.in_(candidate_ids))
        ).one()
        score_stats = {
            "average": round(average, 1) if average is not None else None,
            "max": round(maximum, 1) if maximum is not None else None,
            "scored": scored or 0,
        }

        for label, low, high in SCORE_BANDS:
            count = session.execute(
                select(func.count(CandidateScore.id)).where(
                    CandidateScore.job_id == job_id,
                    CandidateScore.candidate_id.in_(candidate_ids),
                    CandidateScore.overall_score > low,
                    CandidateScore.overall_score <= high,
                )
            ).scalar() or 0
            score_distribution.append({"label": label, "count": count})

        recommendation_distribution = [
            {"label": label, "count": count}
            for label, count in session.execute(
                select(CandidateScore.recommendation, func.count(CandidateScore.id))
                .where(CandidateScore.job_id == job_id, CandidateScore.candidate_id.in_(candidate_ids))
                .group_by(CandidateScore.recommendation)
            )
        ]
        order = {"Strong Match": 0, "Recommended": 1, "Consider": 2, "Low Match": 3}
        recommendation_distribution.sort(key=lambda r: order.get(r["label"], 9))

        thresholds = settings.ats.thresholds
        for key, minimum in (
            ("strong", thresholds.strong_match),
            ("recommended", thresholds.recommended),
            ("consider", thresholds.consider),
        ):
            band_counts[key] = session.execute(
                select(func.count(CandidateScore.id)).where(
                    CandidateScore.job_id == job_id,
                    CandidateScore.candidate_id.in_(candidate_ids),
                    CandidateScore.overall_score >= minimum,
                )
            ).scalar() or 0
        band_counts["low"] = max(0, (score_stats["scored"] or 0) - band_counts["consider"])

        top_rows = session.execute(
            select(Candidate, CandidateScore)
            .join(CandidateScore, CandidateScore.candidate_id == Candidate.id)
            .where(CandidateScore.job_id == job_id, Candidate.id.in_(candidate_ids))
            .order_by(CandidateScore.overall_score.desc())
            .limit(10)
        ).all()
        top_candidates = [
            {
                "rank": index,
                "id": candidate.id,
                "candidate_code": candidate.candidate_code,
                "name": candidate.name or candidate.candidate_code,
                "current_job_title": candidate.current_job_title,
                "current_company": candidate.current_company,
                "total_experience_years": candidate.total_experience_years,
                "score": round(score.overall_score, 1),
                "recommendation": score.recommendation,
                "is_shortlisted": candidate.is_shortlisted,
            }
            for index, (candidate, score) in enumerate(top_rows, start=1)
        ]

    # --- Experience bands -------------------------------------------------
    experience_distribution = []
    for label, low, high in EXPERIENCE_BANDS:
        statement = select(func.count(Candidate.id)).where(
            Candidate.id.in_(candidate_ids), Candidate.total_experience_years >= low
        )
        if high is not None:
            statement = statement.where(Candidate.total_experience_years < high)
        experience_distribution.append({"label": label, "count": session.execute(statement).scalar() or 0})

    unknown_experience = session.execute(
        select(func.count(Candidate.id)).where(
            Candidate.id.in_(candidate_ids), Candidate.total_experience_years.is_(None)
        )
    ).scalar() or 0
    if unknown_experience:
        experience_distribution.append({"label": "Not stated", "count": unknown_experience})

    quality_issues = session.execute(
        select(func.count(func.distinct(DataQualityFlag.candidate_id))).where(
            DataQualityFlag.candidate_id.in_(candidate_ids), DataQualityFlag.severity == "warning"
        )
    ).scalar() or 0

    return {
        "kpis": {
            "total_candidates": total,
            "scored": score_stats["scored"],
            "average_score": score_stats["average"],
            "highest_score": score_stats["max"],
            "strong_matches": band_counts["strong"],
            "recommended_or_better": band_counts["recommended"],
            "consider_or_better": band_counts["consider"],
            "low_matches": band_counts["low"],
            "shortlisted": shortlisted,
            "average_experience": round(avg_experience, 1) if avg_experience is not None else None,
            "min_experience": round(min_experience, 1) if min_experience is not None else None,
            "max_experience": round(max_experience, 1) if max_experience is not None else None,
            "experience_known": experience_count or 0,
            "top_candidate": top_candidates[0]["name"] if top_candidates else None,
            "top_candidate_score": top_candidates[0]["score"] if top_candidates else None,
            "candidates_with_quality_issues": quality_issues,
        },
        "charts": {
            "score_distribution": score_distribution,
            "experience_distribution": experience_distribution,
            "education_distribution": _count_by(session, Candidate.highest_qualification, candidate_ids),
            "location_distribution": _count_by(session, Candidate.location, candidate_ids),
            "top_skills": _count_by(session, Skill.name, candidate_ids, Skill, limit=15),
            "job_title_distribution": _count_by(session, Candidate.current_job_title, candidate_ids),
            "industry_distribution": _count_by(
                session, CandidateAttribute.value, candidate_ids, CandidateAttribute,
                CandidateAttribute.kind == "industry",
            ),
            "institution_distribution": _count_by(session, Education.institution, candidate_ids, Education),
            "certification_distribution": _count_by(session, Certification.name, candidate_ids, Certification),
            "recommendation_distribution": recommendation_distribution,
            "processing_status": _processing_series(session),
            "status_distribution": [
                {"label": label, "count": count}
                for label, count in session.execute(
                    select(Candidate.status, func.count(Candidate.id))
                    .where(Candidate.id.in_(candidate_ids))
                    .group_by(Candidate.status)
                )
            ],
        },
        "top_candidates": top_candidates,
        "job": _job_brief(job),
        "thresholds": settings.ats.thresholds.model_dump(),
        "weights": settings.ats.weights.as_dict(),
        "disclaimer": _DISCLAIMER,
    }


def _processing_series(session: Session) -> List[Dict[str, Any]]:
    return [
        {"label": (status or "unknown").title(), "count": count}
        for status, count in session.execute(
            select(ProcessingLog.status, func.count(ProcessingLog.id)).group_by(ProcessingLog.status)
        )
    ]


def _job_brief(job: Optional[JobDescription]) -> Optional[Dict[str, Any]]:
    if job is None:
        return None
    return {
        "id": job.id,
        "name": job.name,
        "job_title": job.job_title,
        "seniority": job.seniority,
        "minimum_experience_years": job.minimum_experience_years,
    }


def _empty_kpis() -> Dict[str, Any]:
    return {
        "total_candidates": 0, "scored": 0, "average_score": None, "highest_score": None,
        "strong_matches": 0, "recommended_or_better": 0, "consider_or_better": 0, "low_matches": 0,
        "shortlisted": 0, "average_experience": None, "min_experience": None, "max_experience": None,
        "experience_known": 0, "top_candidate": None, "top_candidate_score": None,
        "candidates_with_quality_issues": 0,
    }


_DISCLAIMER = (
    "ATS scores measure how closely a CV matches the selected job description. "
    "They are a job-relevance indicator, not an automatic hiring decision, and no protected "
    "characteristic contributes to them. A recruiter makes the final decision."
)
