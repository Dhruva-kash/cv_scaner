"""Candidate detail, workflow state and side-by-side comparison
(requirements 24, 25, 30)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.models.entities import (
    AuditLog,
    Candidate,
    CandidateScore,
    DuplicatePair,
    JobDescription,
)
from backend.services.normalization.dates import format_duration
from backend.services.normalization.education import top_education
from backend.services.normalization.skills import skills_match

logger = get_logger(__name__)


def _cover_letter_payload(session: Session, candidate: Candidate) -> Optional[Dict[str, Any]]:
    """The attached cover letter, if one was found for this candidate."""
    if not candidate.cover_letter_document_id:
        return None
    from backend.models.entities import SourceDocument

    document = session.get(SourceDocument, candidate.cover_letter_document_id)
    if document is None:
        return None
    return {
        "document_id": document.id,
        "filename": document.filename,
        "path": document.original_path,
        "characters": document.char_count,
        "position_applied": candidate.position_applied,
        "position_applied_source": candidate.position_applied_source,
        "company_applied_to": candidate.company_applied_to,
        "summary": candidate.cover_letter_summary,
        "text": document.text_content or "",
    }


def _load(session: Session, candidate_id: int) -> Optional[Candidate]:
    return session.execute(
        select(Candidate)
        .options(
            selectinload(Candidate.skills),
            selectinload(Candidate.employment),
            selectinload(Candidate.education),
            selectinload(Candidate.certifications),
            selectinload(Candidate.attributes),
            selectinload(Candidate.evidence),
            selectinload(Candidate.quality_flags),
            selectinload(Candidate.scores),
            selectinload(Candidate.source_document),
        )
        .where(Candidate.id == candidate_id)
    ).scalar_one_or_none()


def candidate_detail(
    session: Session, candidate_id: int, job_id: Optional[int] = None
) -> Optional[Dict[str, Any]]:
    """Everything the candidate profile page renders."""
    candidate = _load(session, candidate_id)
    if candidate is None:
        return None

    score = next((s for s in candidate.scores if s.job_id == job_id), None) if job_id else None
    job = session.get(JobDescription, job_id) if job_id else None

    skills_by_category: Dict[str, List[Dict[str, Any]]] = {}
    for skill in sorted(candidate.skills, key=lambda s: s.name.lower()):
        skills_by_category.setdefault(skill.category, []).append(
            {"name": skill.name, "evidence": skill.evidence,
             "proficiency": skill.proficiency}
        )

    attributes: Dict[str, List[str]] = {}
    for attribute in sorted(candidate.attributes, key=lambda a: a.order_index):
        attributes.setdefault(attribute.kind, []).append(attribute.value)

    duplicates = session.execute(
        select(DuplicatePair).where(
            (DuplicatePair.candidate_a_id == candidate_id)
            | (DuplicatePair.candidate_b_id == candidate_id)
        )
    ).scalars().all()

    document = candidate.source_document

    return {
        "id": candidate.id,
        "candidate_code": candidate.candidate_code,
        "overview": {
            "name": candidate.name or "Name not found",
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
            "computed_experience_years": candidate.computed_experience_years,
            "seniority_level": candidate.seniority_level,
            "notice_period": candidate.notice_period,
            "highest_qualification": candidate.highest_qualification,
            "position_applied": candidate.position_applied,
            "position_applied_source": candidate.position_applied_source,
            "company_applied_to": candidate.company_applied_to,
            "status": candidate.status,
            "is_shortlisted": candidate.is_shortlisted,
            "ats_score": round(score.overall_score, 1) if score else None,
            "recommendation": score.recommendation if score else None,
        },
        "summary": {
            "ai_summary": candidate.ai_summary,
            "professional_summary": candidate.professional_summary,
            "career_progression": candidate.career_progression,
            "word_count": len((candidate.ai_summary or "").split()) or None,
        },
        "top_education": top_education(candidate.education, limit=2),
        "cover_letter": _cover_letter_payload(session, candidate),
        "skills": skills_by_category,
        "skill_count": len(candidate.skills),
        "employment": [
            {
                "company": e.company,
                "job_title": e.job_title,
                "seniority_level": e.seniority_level,
                "location": e.location,
                "start_date": e.start_date_raw or e.start_date,
                "end_date": ("Present" if e.is_current else (e.end_date_raw or e.end_date)),
                "is_current": e.is_current,
                "is_relevant": e.is_relevant,
                "duration_months": e.duration_months,
                "duration": format_duration(e.duration_months),
                "responsibilities": e.responsibilities or [],
                "achievements": e.achievements or [],
                "industry": e.industry,
                "evidence": e.evidence,
            }
            for e in sorted(candidate.employment, key=lambda e: e.order_index)
        ],
        "education": [
            {
                "degree": e.degree,
                "degree_normalized": e.degree_normalized,
                "qualification_level": e.qualification_level,
                "specialization": e.specialization,
                "institution": e.institution,
                "location": e.location,
                "start_year": e.start_year,
                "graduation_year": e.graduation_year,
                "grade": e.grade,
                "evidence": e.evidence,
            }
            for e in sorted(candidate.education, key=lambda e: -(e.level_rank or 0))
        ],
        "certifications": [
            {"name": c.name, "issuer": c.issuer, "year": c.year, "identifier": c.identifier, "evidence": c.evidence}
            for c in candidate.certifications
        ],
        "achievements": attributes.get("achievement", []),
        "strengths": attributes.get("strength", []),
        "gaps": attributes.get("gap", []),
        "industries": attributes.get("industry", []),
        "evidence": [
            {
                "field": e.field,
                "value": e.value,
                "evidence": e.evidence,
                "confidence": e.confidence,
                "verified_in_text": e.verified_in_text,
            }
            for e in candidate.evidence
        ],
        "quality_flags": [
            {"code": f.code, "severity": f.severity, "message": f.message, "field": f.field}
            for f in candidate.quality_flags
        ],
        "ats": _score_payload(score, job),
        "recruiter_notes": candidate.recruiter_notes,
        "duplicates": [
            {
                "id": d.id,
                "other_id": d.candidate_b_id if d.candidate_a_id == candidate_id else d.candidate_a_id,
                "similarity": round(d.similarity, 1),
                "match_type": d.match_type,
                "status": d.status,
                "reasons": d.reasons or [],
            }
            for d in duplicates
        ],
        "source": {
            "filename": document.filename if document else None,
            "path": document.original_path if document else None,
            "file_type": document.file_type if document else None,
            "pages": document.page_count if document else None,
            "characters": document.char_count if document else None,
            "extraction_method": document.extraction_method if document else None,
            "is_scanned": document.is_scanned if document else None,
            "parse_warnings": (document.parse_warnings or []) if document else [],
        },
        "provenance": {
            "extraction_model": candidate.extraction_model,
            "extraction_version": candidate.extraction_version,
            "extraction_confidence": candidate.extraction_confidence,
            "injection_flags": candidate.injection_flags or [],
            "created_at": candidate.created_at.isoformat() if candidate.created_at else None,
            "updated_at": candidate.updated_at.isoformat() if candidate.updated_at else None,
        },
        "available_scores": [
            {"job_id": s.job_id, "score": round(s.overall_score, 1), "recommendation": s.recommendation}
            for s in candidate.scores
        ],
    }


def _score_payload(score: Optional[CandidateScore], job: Optional[JobDescription]) -> Optional[Dict[str, Any]]:
    if score is None:
        return None
    return {
        "job_id": score.job_id,
        "job_name": job.name if job else None,
        "overall_score": round(score.overall_score, 1),
        "recommendation": score.recommendation,
        "components": {
            "skills": round(score.skills_score, 1),
            "experience": round(score.experience_score, 1),
            "seniority": round(score.seniority_score, 1),
            "education": round(score.education_score, 1),
            "industry": round(score.industry_score, 1),
            "certifications": round(score.certification_score, 1),
        },
        "matched_requirements": score.matched_requirements or [],
        "missing_requirements": score.missing_requirements or [],
        "additional_strengths": score.additional_strengths or [],
        "weights": score.weights or {},
        "breakdown": score.breakdown or {},
        "engine_version": score.engine_version,
        "computed_at": score.computed_at.isoformat() if score.computed_at else None,
    }


# ---------------------------------------------------------------------------
# Workflow
# ---------------------------------------------------------------------------

def update_candidate(
    session: Session,
    candidate_id: int,
    *,
    status: Optional[str] = None,
    is_shortlisted: Optional[bool] = None,
    recruiter_notes: Optional[str] = None,
) -> Dict[str, Any]:
    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise ValueError(f"Candidate {candidate_id} does not exist.")

    changes: Dict[str, Any] = {}
    if status is not None:
        allowed = get_settings().statuses
        if status not in allowed:
            raise ValueError(f"Status must be one of: {', '.join(allowed)}")
        changes["status"] = {"from": candidate.status, "to": status}
        candidate.status = status
        # Keeping the flag in step with the status avoids the two disagreeing.
        if status == "Shortlisted":
            candidate.is_shortlisted = True

    if is_shortlisted is not None:
        changes["is_shortlisted"] = {"from": candidate.is_shortlisted, "to": is_shortlisted}
        candidate.is_shortlisted = is_shortlisted

    if recruiter_notes is not None:
        changes["recruiter_notes"] = {"length": len(recruiter_notes)}
        candidate.recruiter_notes = recruiter_notes[:8000]

    if changes:
        session.add(
            AuditLog(
                entity_type="candidate",
                entity_id=candidate_id,
                action="updated",
                detail=changes,
            )
        )
    session.flush()

    return {
        "id": candidate.id,
        "candidate_code": candidate.candidate_code,
        "status": candidate.status,
        "is_shortlisted": candidate.is_shortlisted,
        "recruiter_notes": candidate.recruiter_notes,
    }


def bulk_update(
    session: Session,
    candidate_ids: Sequence[int],
    *,
    status: Optional[str] = None,
    is_shortlisted: Optional[bool] = None,
) -> Dict[str, Any]:
    updated = 0
    for candidate_id in candidate_ids:
        try:
            update_candidate(session, candidate_id, status=status, is_shortlisted=is_shortlisted)
            updated += 1
        except ValueError as exc:
            logger.warning("Bulk update skipped candidate %s: %s", candidate_id, exc)
    return {"updated": updated, "requested": len(candidate_ids)}


def _delete_if_ours(document: "SourceDocument") -> Optional[str]:
    """Delete a document's file when the application owns it.

    Files copied in through the browser live in the CV folder and are the
    application's to delete. A file in a folder the recruiter pointed at is
    theirs, and is left exactly where it is.
    """
    from pathlib import Path as _Path

    path = _Path(document.original_path or "")
    try:
        owned = path.resolve().is_relative_to(_Path(get_settings().storage.cv_directory).resolve())
    except (OSError, ValueError):
        return None
    if not owned:
        return None
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not delete %s: %s", path, exc)
        return None
    return document.filename


def remove_candidates(session: Session, candidate_ids: Sequence[int]) -> Dict[str, Any]:
    """Remove candidates and everything read from their CVs.

    The stored CV text and any cover letter go with them, and the processing
    log no longer names the file. The CV and cover letter files are deleted too
    when they sit in the application's own CV folder; a file in a folder the
    recruiter pointed at is left alone. Only each file's hash is kept, so the
    next folder run does not quietly add the CV back; uploading it again does.

    Returns the codes removed, the files deleted, and the files left in place.
    """
    from sqlalchemy import or_, update

    from backend.models.entities import ProcessingLog, RemovedFile, SourceDocument

    removed: List[str] = []
    deleted: List[str] = []
    kept: List[str] = []
    rows = session.execute(
        select(Candidate).where(Candidate.id.in_(list(dict.fromkeys(candidate_ids))))
    ).scalars().all()
    for candidate in rows:
        documents = [d for d in (candidate.source_document, candidate.cover_letter_document) if d is not None]
        code = candidate.candidate_code
        session.execute(
            update(ProcessingLog)
            .where(ProcessingLog.candidate_id == candidate.id)
            .values(filename="(removed CV)", file_path=None)
        )
        session.delete(candidate)
        session.flush()

        for document in documents:
            still_used = session.execute(
                select(Candidate.id).where(
                    or_(Candidate.source_document_id == document.id,
                        Candidate.cover_letter_document_id == document.id)
                )
            ).first()
            if still_used is None:
                gone = _delete_if_ours(document)
                (deleted if gone else kept).append(document.filename)
                session.delete(document)
            known = session.execute(
                select(RemovedFile.id).where(RemovedFile.file_hash == document.file_hash)
            ).first()
            if known is None:
                session.add(RemovedFile(file_hash=document.file_hash))

        # The code only: a removal is often a request to forget the person.
        session.add(AuditLog(entity_type="candidate", entity_id=candidate.id, action="removed",
                             detail={"candidate_code": code}))
        session.flush()
        removed.append(code)
    return {"codes": removed, "files_deleted": deleted, "files_kept": kept}


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

# Comparison is unbounded, but each extra candidate is another column of a very
# wide table and another detail load. Past this the page stops being readable
# and the request gets slow, so it is refused with a clear message.
MAX_COMPARE = 40


def compare_candidates(
    session: Session, candidate_ids: Sequence[int], job_id: Optional[int] = None
) -> Dict[str, Any]:
    """Side-by-side comparison of any number of candidates, two or more."""
    unique_ids = list(dict.fromkeys(candidate_ids))
    if len(unique_ids) < 2:
        raise ValueError("Select at least 2 candidates to compare.")
    if len(unique_ids) > MAX_COMPARE:
        raise ValueError(
            f"Comparing {len(unique_ids)} candidates at once is more than the table can show. "
            f"Select up to {MAX_COMPARE}, or filter the list and export to Excel instead."
        )

    details = [candidate_detail(session, cid, job_id) for cid in unique_ids]
    found = [d for d in details if d is not None]
    if len(found) < 2:
        raise ValueError("At least two of the selected candidates could not be found.")

    skill_sets = {
        d["candidate_code"]: {s["name"] for group in d["skills"].values() for s in group} for d in found
    }
    all_sets = list(skill_sets.values())
    common_skills = sorted(set.intersection(*all_sets)) if all_sets else []
    unique_skills = {
        code: sorted(skills - set().union(*(s for c, s in skill_sets.items() if c != code)))
        for code, skills in skill_sets.items()
    }

    # Metric rows, each flagged with the strongest value on a job-relevant basis.
    metrics = _comparison_metrics(found)

    job = session.get(JobDescription, job_id) if job_id else None
    requirement_matrix = _requirement_matrix(found, job) if job else []

    scored = [d for d in found if d["overview"]["ats_score"] is not None]
    strongest = max(scored, key=lambda d: d["overview"]["ats_score"]) if scored else None

    return {
        "job": {"id": job.id, "name": job.name} if job else None,
        "candidates": [
            {
                "id": d["id"],
                "candidate_code": d["candidate_code"],
                "name": d["overview"]["name"],
                "current_job_title": d["overview"]["current_job_title"],
                "current_company": d["overview"]["current_company"],
                "location": d["overview"]["location"],
                "total_experience_years": d["overview"]["total_experience_years"],
                "relevant_experience_years": d["overview"]["relevant_experience_years"],
                "highest_qualification": d["overview"]["highest_qualification"],
                "highest_degree": next(
                    (e["degree"] for e in d["education"] if e.get("degree")), None
                ),
                "seniority_level": d["overview"]["seniority_level"],
                "ats_score": d["overview"]["ats_score"],
                "recommendation": d["overview"]["recommendation"],
                "components": (d["ats"] or {}).get("components", {}),
                "skill_count": d["skill_count"],
                "certifications": [c["name"] for c in d["certifications"]],
                "strengths": d["strengths"][:6],
                "gaps": d["gaps"][:6],
                "industries": d["industries"],
                "missing_requirements": [
                    m.get("requirement") for m in ((d["ats"] or {}).get("missing_requirements") or [])
                ],
                "matched_requirements": [
                    m.get("requirement") for m in ((d["ats"] or {}).get("matched_requirements") or [])
                ],
                "is_shortlisted": d["overview"]["is_shortlisted"],
                "status": d["overview"]["status"],
            }
            for d in found
        ],
        "metrics": metrics,
        "common_skills": common_skills,
        "unique_skills": unique_skills,
        "requirement_matrix": requirement_matrix,
        "strongest": (
            {
                "candidate_code": strongest["candidate_code"],
                "name": strongest["overview"]["name"],
                "score": strongest["overview"]["ats_score"],
            }
            if strongest
            else None
        ),
        "note": (
            "The highlighted candidate has the highest job-relevance score on the criteria shown. "
            "This is not a hiring recommendation."
        ),
    }


def _comparison_metrics(details: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build metric rows and mark the leader on each job-relevant numeric row."""
    rows: List[Dict[str, Any]] = []

    def numeric_row(label: str, getter, suffix: str = "") -> None:
        values = {d["candidate_code"]: getter(d) for d in details}
        present = {k: v for k, v in values.items() if isinstance(v, (int, float))}
        best = max(present, key=lambda k: present[k]) if present else None
        rows.append(
            {
                "metric": label,
                "values": {
                    k: (f"{v:g}{suffix}" if isinstance(v, (int, float)) else "Not stated")
                    for k, v in values.items()
                },
                "raw": values,
                "best": best,
                "higher_is_better": True,
            }
        )

    def text_row(label: str, getter) -> None:
        rows.append(
            {
                "metric": label,
                "values": {d["candidate_code"]: (getter(d) or "Not stated") for d in details},
                "raw": {d["candidate_code"]: getter(d) for d in details},
                "best": None,
                "higher_is_better": False,
            }
        )

    numeric_row("ATS Score", lambda d: d["overview"]["ats_score"])
    numeric_row("Total Experience", lambda d: d["overview"]["total_experience_years"], " yrs")
    numeric_row("Relevant Experience", lambda d: d["overview"]["relevant_experience_years"], " yrs")
    numeric_row("Skills Match", lambda d: (d["ats"] or {}).get("components", {}).get("skills"), "%")
    numeric_row("Experience Score", lambda d: (d["ats"] or {}).get("components", {}).get("experience"), "%")
    numeric_row("Seniority Score", lambda d: (d["ats"] or {}).get("components", {}).get("seniority"), "%")
    numeric_row("Education Score", lambda d: (d["ats"] or {}).get("components", {}).get("education"), "%")
    numeric_row("Industry Match", lambda d: (d["ats"] or {}).get("components", {}).get("industry"), "%")
    numeric_row("Certification Score", lambda d: (d["ats"] or {}).get("components", {}).get("certifications"), "%")
    numeric_row("Skills Listed", lambda d: d["skill_count"])
    numeric_row("Certifications", lambda d: len(d["certifications"]))
    text_row("Education", lambda d: d["overview"]["highest_qualification"])
    text_row("Current Title", lambda d: d["overview"]["current_job_title"])
    text_row("Current Company", lambda d: d["overview"]["current_company"])
    text_row("Seniority", lambda d: d["overview"]["seniority_level"])
    text_row("Recommendation", lambda d: d["overview"]["recommendation"])
    return rows


def _requirement_matrix(details: List[Dict[str, Any]], job: JobDescription) -> List[Dict[str, Any]]:
    """One row per job requirement showing which candidates evidence it."""
    from backend.models.entities import JobRequirement
    from sqlalchemy.orm import object_session

    session = object_session(job)
    if session is None:
        return []

    requirements = session.execute(
        select(JobRequirement).where(
            JobRequirement.job_id == job.id,
            JobRequirement.kind.in_(("required_skill", "preferred_skill")),
        )
    ).scalars().all()

    matrix: List[Dict[str, Any]] = []
    for requirement in requirements:
        row: Dict[str, Any] = {
            "requirement": requirement.value,
            "kind": "Required" if requirement.kind == "required_skill" else "Preferred",
            "candidates": {},
        }
        for detail in details:
            skills = [s["name"] for group in detail["skills"].values() for s in group]
            hit = next((s for s in skills if skills_match(requirement.value, s)), None)
            row["candidates"][detail["candidate_code"]] = hit or None
        matrix.append(row)

    matrix.sort(key=lambda r: (r["kind"] != "Required", r["requirement"].lower()))
    return matrix
