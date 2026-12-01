"""Job description management and score recalculation."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.schemas import ApiMessage, JobDescriptionRequest, JobUpdateRequest, RowId
from backend.core.logging_config import get_logger
from backend.core.security import sanitize_filename
from backend.database.session import get_db
from backend.models.entities import JobDescription, JobRequirement
from backend.schemas.jd import JDExtraction
from backend.services.matching.service import (
    JobExtractionError,
    extract_job_description,
    get_active_job,
    job_facts,
    save_job_description,
    score_all_candidates,
    set_active_job,
)

router = APIRouter(prefix="/api/jobs", tags=["job-descriptions"])
logger = get_logger(__name__)


def _job_payload(session: Session, job: JobDescription) -> Dict[str, Any]:
    requirements = session.execute(
        select(JobRequirement).where(JobRequirement.job_id == job.id)
    ).scalars().all()
    by_kind: Dict[str, List[str]] = {}
    for requirement in requirements:
        by_kind.setdefault(requirement.kind, []).append(requirement.value)

    from backend.models.entities import CandidateScore
    from sqlalchemy import func

    scored = session.execute(
        select(func.count(CandidateScore.id)).where(CandidateScore.job_id == job.id)
    ).scalar() or 0

    return {
        "id": job.id,
        "name": job.name,
        "job_title": job.job_title,
        "seniority": job.seniority,
        "minimum_experience_years": job.minimum_experience_years,
        "maximum_experience_years": job.maximum_experience_years,
        "location": job.location,
        "employment_type": job.employment_type,
        "required_skills": by_kind.get("required_skill", []),
        "preferred_skills": by_kind.get("preferred_skill", []),
        "certifications": by_kind.get("certification", []),
        "industry_requirements": by_kind.get("industry", list(job.industry_requirements or [])),
        "education_requirements": list(job.education_requirements or []),
        "minimum_education_rank": job.minimum_education_rank,
        "responsibilities": list(job.responsibilities or []),
        "is_active": job.is_active,
        "source_filename": job.source_filename,
        "extraction_model": job.extraction_model,
        "scored_candidates": scored,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


@router.get("")
def list_jobs(db: Session = Depends(get_db)) -> Dict[str, Any]:
    jobs = db.execute(select(JobDescription).order_by(JobDescription.id.desc())).scalars().all()
    active = get_active_job(db)
    return {
        "jobs": [_job_payload(db, job) for job in jobs],
        "active_job_id": active.id if active else None,
    }


@router.get("/{job_id}")
def get_job(job_id: RowId, db: Session = Depends(get_db)) -> Dict[str, Any]:
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job description {job_id} does not exist.")
    payload = _job_payload(db, job)
    payload["raw_text"] = job.raw_text
    return payload


@router.post("")
def create_job(request: JobDescriptionRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Extract requirements from JD text and save it."""
    if not request.text.strip():
        raise HTTPException(status_code=400, detail="The job description text is empty.")

    existing = db.get(JobDescription, request.job_id) if request.job_id else None
    if request.job_id and existing is None:
        raise HTTPException(status_code=404, detail=f"Job description {request.job_id} does not exist.")

    try:
        extraction, meta = extract_job_description(request.text, request.name)
    except JobExtractionError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"The local model could not extract requirements from this job description. {exc} "
                "Check the model server on the Settings page, or save the job and edit the requirements by hand."
            ),
        ) from exc

    job = save_job_description(
        db,
        name=request.name,
        raw_text=request.text,
        extraction=extraction,
        model=meta.get("model"),
        existing=existing,
        activate=request.activate,
    )
    db.commit()

    payload = _job_payload(db, job)
    payload["extraction_meta"] = meta
    return payload


@router.post("/upload")
async def upload_job(
    name: str = "", file: UploadFile = File(...), db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """Read a JD from a local .txt, .md, .pdf or .docx file."""
    from backend.services.cv_parser.base import ParserError
    from backend.services.cv_parser.dispatcher import parse_file

    filename = sanitize_filename(file.filename or "job_description.txt", "job_description.txt")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".txt", ".md", ".pdf", ".docx", ".rtf"}:
        raise HTTPException(
            status_code=400,
            detail=f"{suffix or 'This file type'} is not supported. Use .txt, .md, .pdf, .docx or .rtf.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    # Written to a temporary location because the parsers read from disk.
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir) / filename
        temp_path.write_bytes(content)
        try:
            parsed = parse_file(temp_path)
        except ParserError as exc:
            raise HTTPException(status_code=400, detail=f"The file could not be read: {exc}") from exc

    if not parsed.text.strip():
        raise HTTPException(status_code=400, detail="No text could be extracted from that file.")

    try:
        extraction, meta = extract_job_description(parsed.text, name or Path(filename).stem)
    except JobExtractionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    job = save_job_description(
        db,
        name=name or Path(filename).stem,
        raw_text=parsed.text,
        extraction=extraction,
        model=meta.get("model"),
        source_filename=filename,
        activate=True,
    )
    db.commit()

    payload = _job_payload(db, job)
    payload["extraction_meta"] = meta
    return payload


@router.put("/{job_id}")
def update_job(job_id: RowId, request: JobUpdateRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Correct extracted requirements by hand.

    The recruiter is the authority on what the role needs; the model's reading is
    only a starting point.
    """
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job description {job_id} does not exist.")

    current = _job_payload(db, job)
    patch = request.model_dump(exclude_none=True)

    extraction = JDExtraction(
        job_title=patch.get("job_title", current["job_title"]),
        seniority=patch.get("seniority", current["seniority"]),
        required_skills=patch.get("required_skills", current["required_skills"]),
        preferred_skills=patch.get("preferred_skills", current["preferred_skills"]),
        minimum_experience_years=patch.get("minimum_experience_years", current["minimum_experience_years"]),
        maximum_experience_years=patch.get("maximum_experience_years", current["maximum_experience_years"]),
        education_requirements=patch.get("education_requirements", current["education_requirements"]),
        certifications=patch.get("certifications", current["certifications"]),
        industry_requirements=patch.get("industry_requirements", current["industry_requirements"]),
        responsibilities=current["responsibilities"],
        location=current["location"],
        employment_type=current["employment_type"],
    )

    job = save_job_description(
        db,
        name=patch.get("name", job.name),
        raw_text=job.raw_text or "",
        extraction=extraction,
        model=f"{job.extraction_model or 'unknown'} (edited by recruiter)",
        existing=job,
        activate=job.is_active,
    )
    db.commit()
    return _job_payload(db, job)


@router.post("/{job_id}/activate")
def activate(job_id: RowId, db: Session = Depends(get_db)) -> ApiMessage:
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job description {job_id} does not exist.")
    set_active_job(db, job_id)
    db.commit()
    return ApiMessage(ok=True, message=f"'{job.name}' is now the active job description.")


@router.post("/{job_id}/score")
def score(job_id: RowId, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Recalculate every candidate's score against this job.

    Deterministic and local: this never calls the model.
    """
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job description {job_id} does not exist.")

    result = score_all_candidates(db, job)
    db.commit()
    result["note"] = "Scores were recalculated from stored candidate data. No CV was re-read and no model call was made."
    return result


@router.post("/rescore-all")
def rescore_all(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Recalculate every job after a weights or threshold change."""
    from backend.services.matching.service import rescore_everything

    results = rescore_everything(db)
    db.commit()
    return {
        "jobs_rescored": len(results),
        "results": results,
        "note": "Recalculated from stored candidate data. No CV was re-read and no model call was made.",
    }


@router.delete("/{job_id}")
def delete_job(job_id: RowId, db: Session = Depends(get_db)) -> ApiMessage:
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job description {job_id} does not exist.")
    name = job.name
    db.delete(job)
    db.commit()
    return ApiMessage(ok=True, message=f"Deleted '{name}' and its scores. Candidate records were not touched.")


@router.get("/{job_id}/requirements")
def requirements(job_id: RowId, db: Session = Depends(get_db)) -> Dict[str, Any]:
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job description {job_id} does not exist.")
    facts = job_facts(db, job)
    return {
        "job_id": job_id,
        "required_skills": facts.required_skills,
        "preferred_skills": facts.preferred_skills,
        "minimum_experience_years": facts.minimum_experience_years,
        "seniority": facts.seniority,
        "education_requirements": facts.education_requirements,
        "industry_requirements": facts.industry_requirements,
        "certifications": facts.certifications,
    }
