"""Assembles candidate records for export and drives the workbook builder."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.core.logging_config import get_logger
from backend.models.entities import (
    AuditLog,
    Candidate,
    CandidateScore,
    JobDescription,
    ProcessingLog,
)
from backend.schemas.jd import SearchFilters
from backend.services.excel.builder import build_workbook, save_workbook
from backend.services.matching.search import build_query

logger = get_logger(__name__)


def _score_dict(score: Optional[CandidateScore]) -> Dict[str, Any]:
    if score is None:
        return {}
    return {
        "overall_score": round(score.overall_score, 1),
        "skills_score": round(score.skills_score, 1),
        "experience_score": round(score.experience_score, 1),
        "seniority_score": round(score.seniority_score, 1),
        "education_score": round(score.education_score, 1),
        "industry_score": round(score.industry_score, 1),
        "certification_score": round(score.certification_score, 1),
        "recommendation": score.recommendation,
        "matched_requirements": score.matched_requirements or [],
        "missing_requirements": score.missing_requirements or [],
        "additional_strengths": score.additional_strengths or [],
    }


def candidate_export_record(candidate: Candidate, job_id: Optional[int]) -> Dict[str, Any]:
    """Flatten one candidate and all its child rows for the workbook."""
    score = None
    if job_id is not None:
        score = next((s for s in candidate.scores if s.job_id == job_id), None)

    attributes: Dict[str, List[str]] = {}
    for attribute in candidate.attributes:
        attributes.setdefault(attribute.kind, []).append(attribute.value)

    return {
        "id": candidate.id,
        "candidate_code": candidate.candidate_code,
        "name": candidate.name,
        "email": candidate.email,
        "phone": candidate.phone,
        "location": candidate.location,
        "linkedin": candidate.linkedin,
        "portfolio": candidate.portfolio,
        "website": candidate.website,
        "current_job_title": candidate.current_job_title,
        "current_company": candidate.current_company,
        "total_experience_years": candidate.total_experience_years,
        "relevant_experience_years": candidate.relevant_experience_years,
        "seniority_level": candidate.seniority_level,
        "highest_qualification": candidate.highest_qualification,
        "highest_degree": candidate.highest_degree,
        "highest_specialization": candidate.highest_specialization,
        "highest_institution": candidate.highest_institution,
        "graduation_year": candidate.graduation_year,
        "professional_summary": candidate.professional_summary,
        "ai_summary": candidate.ai_summary,
        "status": candidate.status,
        "is_shortlisted": candidate.is_shortlisted,
        "recruiter_notes": candidate.recruiter_notes,
        "processing_status": candidate.processing_status,
        "cv_filename": candidate.source_document.filename if candidate.source_document else None,
        "skills": [{"name": s.name, "category": s.category} for s in candidate.skills],
        "employment": [
            {
                "company": e.company,
                "job_title": e.job_title,
                "start_date": e.start_date,
                "end_date": e.end_date,
                "start_date_raw": e.start_date_raw,
                "end_date_raw": e.end_date_raw,
                "is_current": e.is_current,
                "duration_months": e.duration_months,
            }
            for e in sorted(candidate.employment, key=lambda e: e.order_index)
        ],
        "education": [
            {
                "degree": e.degree,
                "qualification_level": e.qualification_level,
                "specialization": e.specialization,
                "institution": e.institution,
                "graduation_year": e.graduation_year,
                "grade": e.grade,
            }
            for e in sorted(candidate.education, key=lambda e: e.order_index)
        ],
        "certifications": [
            {"name": c.name, "issuer": c.issuer, "year": c.year} for c in candidate.certifications
        ],
        "achievements": attributes.get("achievement", []),
        "strengths": attributes.get("strength", []),
        "gaps": attributes.get("gap", []),
        "industries": attributes.get("industry", []),
        "quality_flags": [
            {"code": f.code, "severity": f.severity, "message": f.message}
            for f in candidate.quality_flags
        ],
        "score": _score_dict(score),
    }


def _load_for_export(
    session: Session, candidate_ids: Sequence[int], job_id: Optional[int]
) -> List[Dict[str, Any]]:
    if not candidate_ids:
        return []

    candidates = list(
        session.execute(
            select(Candidate)
            .options(
                selectinload(Candidate.skills),
                selectinload(Candidate.employment),
                selectinload(Candidate.education),
                selectinload(Candidate.certifications),
                selectinload(Candidate.attributes),
                selectinload(Candidate.quality_flags),
                selectinload(Candidate.scores),
                selectinload(Candidate.source_document),
            )
            .where(Candidate.id.in_(list(candidate_ids)))
        ).scalars().unique().all()
    )

    records = [candidate_export_record(c, job_id) for c in candidates]
    # Rank by score so the workbook opens on the strongest candidates.
    records.sort(
        key=lambda r: (r["score"].get("overall_score") is None, -(r["score"].get("overall_score") or 0), r["candidate_code"])
    )
    return records


def _processing_log(session: Session, candidate_ids: Sequence[int]) -> List[Dict[str, Any]]:
    statement = select(ProcessingLog).order_by(ProcessingLog.id)
    entries = list(session.execute(statement).scalars().all())
    ids = set(candidate_ids)
    # Keep failures regardless of scope: the recruiter needs to see what did not
    # make it into the export.
    return [
        {
            "filename": e.filename,
            "candidate_code": e.candidate_code,
            "status": e.status,
            "stage": e.stage,
            "model": e.model,
            "extraction_version": e.extraction_version,
            "attempts": e.attempts,
            "duration_ms": e.duration_ms,
            "started_at": e.started_at.isoformat(sep=" ", timespec="seconds") if e.started_at else None,
            "completed_at": e.completed_at.isoformat(sep=" ", timespec="seconds") if e.completed_at else None,
            "error": e.error,
        }
        for e in entries
        if e.status != "success" or e.candidate_id in ids
    ]


def export_candidates(
    session: Session,
    *,
    scope: str = "all",
    filters: Optional[SearchFilters] = None,
    candidate_ids: Optional[Sequence[int]] = None,
    job_id: Optional[int] = None,
    filename: Optional[str] = None,
) -> Dict[str, Any]:
    """Build and save a workbook.

    ``scope`` is one of ``all``, ``filtered``, ``shortlist`` or ``selection``.
    """
    job: Optional[JobDescription] = session.get(JobDescription, job_id) if job_id else None

    if scope == "selection":
        ids = list(candidate_ids or [])
        default_name = "Selected_Candidates.xlsx"
        scope_label = f"{len(ids)} selected candidate(s)"

    elif scope == "shortlist":
        working = filters or SearchFilters()
        working = working.model_copy(update={"shortlisted_only": True})
        ids = list(
            session.execute(build_query(session, working, job_id=job_id).with_only_columns(Candidate.id))
            .scalars()
            .all()
        )
        default_name = "Shortlisted_Candidates.xlsx"
        scope_label = "Shortlisted candidates"

    elif scope == "filtered":
        working = filters or SearchFilters()
        ids = list(
            session.execute(build_query(session, working, job_id=job_id).with_only_columns(Candidate.id))
            .scalars()
            .all()
        )
        default_name = "Filtered_Candidates.xlsx"
        scope_label = "Filtered candidates"

    else:
        ids = list(
            session.execute(
                select(Candidate.id).where(Candidate.processing_status == "success")
            ).scalars().all()
        )
        default_name = "Candidate_Database.xlsx"
        scope_label = "All candidates"

    records = _load_for_export(session, ids, job_id)
    if not records:
        raise ValueError(
            "No candidates match this export. Process some CVs, or widen the filters, and try again."
        )

    context = {
        "scope": scope_label,
        "job_name": job.name if job else None,
        "job_title": job.job_title if job else None,
    }
    workbook = build_workbook(
        records, context=context, processing_log=_processing_log(session, ids)
    )
    path = save_workbook(workbook, filename or default_name)

    session.add(
        AuditLog(
            entity_type="export",
            entity_id=job_id,
            action="excel",
            detail={"scope": scope, "candidates": len(records), "file": path.name, "job_id": job_id},
        )
    )
    session.flush()

    return {
        "file": path.name,
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "candidates": len(records),
        "scope": scope,
        "job_id": job_id,
        "sheets": [
            "Dashboard", "Candidate Database", "Candidate Skills", "Employment History",
            "Education", "ATS Analysis", "Certifications", "Data Quality", "Processing Log",
        ],
    }


def list_exports(session: Session) -> List[Dict[str, Any]]:
    """Files present in the export directory, newest first."""
    from backend.core.config import get_settings

    directory = Path(get_settings().storage.export_directory)
    if not directory.exists():
        return []

    files = []
    for path in directory.glob("*.xlsx"):
        try:
            stat = path.stat()
        except OSError:
            continue
        files.append(
            {
                "file": path.name,
                "size_bytes": stat.st_size,
                "size_kb": round(stat.st_size / 1024, 1),
                "modified": stat.st_mtime,
            }
        )
    files.sort(key=lambda f: f["modified"], reverse=True)
    return files
