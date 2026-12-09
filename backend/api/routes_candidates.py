"""Candidate table, search, detail, comparison, shortlisting and duplicates."""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.schemas import (
    ApiMessage,
    BulkUpdateRequest,
    CandidateUpdateRequest,
    CompareRequest,
    DuplicateReviewRequest,
    NaturalLanguageSearchRequest,
    OptionalRowId,
    RemoveCandidatesRequest,
    RowId,
    SavedFilterRequest,
    SearchRequest,
)
from backend.core.logging_config import get_logger
from backend.database.session import get_db
from backend.models.entities import Candidate, JobDescription, SavedFilter, SourceDocument
from backend.schemas.jd import SearchFilters
from backend.services.duplicate_detection.detector import (
    detect_duplicates,
    duplicate_summary,
    list_duplicates,
    review_duplicate,
)
from backend.services.matching.candidate_service import (
    bulk_update,
    candidate_detail,
    compare_candidates,
    remove_candidates,
    update_candidate,
)
from backend.services.matching.search import (
    filter_options,
    natural_language_filters,
    search_candidates,
)
from backend.services.matching.service import get_active_job

router = APIRouter(prefix="/api/candidates", tags=["candidates"])
logger = get_logger(__name__)


def _resolve_job_id(db: Session, job_id: Optional[int]) -> Optional[int]:
    """Fall back to the active job so the table is ranked by default."""
    if job_id is not None:
        return job_id
    active = get_active_job(db)
    return active.id if active else None


@router.post("/search")
def search(request: SearchRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    job_id = _resolve_job_id(db, request.job_id)
    return search_candidates(
        db,
        request.filters,
        job_id=job_id,
        sort_by=request.sort_by,
        sort_desc=request.sort_desc,
        page=request.page,
        page_size=request.page_size,
        include_failed=request.include_failed,
    )


@router.post("/search/natural")
def natural_search(
    request: NaturalLanguageSearchRequest, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """Translate a phrase into filters, then run those filters in SQL."""
    if not request.query.strip():
        raise HTTPException(status_code=400, detail="Enter something to search for.")

    filters, meta = natural_language_filters(request.query)
    job_id = _resolve_job_id(db, request.job_id)
    results = search_candidates(
        db,
        filters,
        job_id=job_id,
        sort_by=request.sort_by,
        sort_desc=request.sort_desc,
        page=request.page,
        page_size=request.page_size,
    )
    results["query"] = request.query
    results["interpreted_filters"] = filters.model_dump(exclude_defaults=True)
    results["translation"] = meta
    return results


@router.get("/filters/options")
def options(db: Session = Depends(get_db)) -> Dict[str, Any]:
    return filter_options(db)


@router.get("/{candidate_id}")
def detail(
    candidate_id: RowId, job_id: OptionalRowId = None, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    resolved = _resolve_job_id(db, job_id)
    payload = candidate_detail(db, candidate_id, resolved)
    if payload is None:
        raise HTTPException(status_code=404, detail=f"Candidate {candidate_id} does not exist.")
    return payload


@router.put("/{candidate_id}")
def update(
    candidate_id: RowId, request: CandidateUpdateRequest, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    try:
        result = update_candidate(
            db,
            candidate_id,
            status=request.status,
            is_shortlisted=request.is_shortlisted,
            recruiter_notes=request.recruiter_notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return result


@router.post("/bulk-update")
def bulk(request: BulkUpdateRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    if not request.candidate_ids:
        raise HTTPException(status_code=400, detail="No candidates were selected.")
    result = bulk_update(
        db, request.candidate_ids, status=request.status, is_shortlisted=request.is_shortlisted
    )
    db.commit()
    return result


@router.post("/compare")
def compare(request: CompareRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    try:
        return compare_candidates(db, request.candidate_ids, _resolve_job_id(db, request.job_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{candidate_id}/score/{job_id}")
def score_explanation(candidate_id: RowId, job_id: RowId, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The full audit trail behind one score (requirement 46)."""
    from backend.services.matching.service import explain_score

    payload = explain_score(db, candidate_id, job_id)
    if payload is None:
        raise HTTPException(
            status_code=404,
            detail="This candidate has no score for that job. Run scoring for the job first.",
        )
    return payload


@router.post("/{candidate_id}/gap-analysis")
def gap_analysis(
    candidate_id: RowId, job_id: OptionalRowId = None, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """Optional qualitative fit narrative from the local model."""
    from backend.services.matching.service import generate_gap_analysis

    candidate = db.get(Candidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail=f"Candidate {candidate_id} does not exist.")

    resolved = _resolve_job_id(db, job_id)
    job = db.get(JobDescription, resolved) if resolved else None
    if job is None:
        raise HTTPException(status_code=400, detail="Select a job description first.")

    text = generate_gap_analysis(db, candidate, job)
    if text is None:
        raise HTTPException(
            status_code=503,
            detail="The local model is not reachable, so the narrative could not be generated. The numeric score is unaffected.",
        )
    return {"candidate_id": candidate_id, "job_id": job.id, "analysis": text}


@router.post("/{candidate_id}/summary")
def regenerate_summary(candidate_id: RowId, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Rewrite the candidate summary, subject to the same grounding check."""
    from backend.models.entities import DataQualityFlag
    from backend.services.extraction.summaries import generate_summary, verify_summary

    candidate = db.get(Candidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail=f"Candidate {candidate_id} does not exist.")

    summary = generate_summary(db, candidate)
    if summary is None:
        raise HTTPException(status_code=503, detail="The local model is not reachable.")

    source_text = candidate.source_document.text_content if candidate.source_document else None
    verified, unsupported = verify_summary(summary, source_text)

    # Clear any earlier verdict before recording this attempt's.
    db.query(DataQualityFlag).filter(
        DataQualityFlag.candidate_id == candidate_id,
        DataQualityFlag.code == "summary_discarded",
    ).delete(synchronize_session=False)

    if unsupported:
        db.add(
            DataQualityFlag(
                candidate_id=candidate_id,
                code="summary_discarded",
                severity="warning",
                message=(
                    "The generated summary was discarded because it named "
                    f"{len(unsupported)} skill(s) that do not appear on the CV: "
                    f"{', '.join(unsupported[:8])}. A larger local model produces more reliable summaries."
                ),
                field="ai_summary",
            )
        )
        db.commit()
        raise HTTPException(
            status_code=422,
            detail=(
                f"The model wrote a summary naming {', '.join(unsupported[:5])}, which the CV does not "
                "mention, so it was discarded. Try again, or configure a larger model."
            ),
        )

    candidate.ai_summary = verified
    db.commit()
    return {"candidate_id": candidate_id, "ai_summary": verified}


@router.get("/{candidate_id}/cv")
def open_cv(candidate_id: RowId, db: Session = Depends(get_db)) -> FileResponse:
    """Serve the original CV file (requirement 24).

    The path comes from the database, never from the request, and is checked to
    still exist before being served.
    """
    document = db.execute(
        select(SourceDocument)
        .join(Candidate, Candidate.source_document_id == SourceDocument.id)
        .where(Candidate.id == candidate_id)
    ).scalar_one_or_none()

    if document is None:
        raise HTTPException(status_code=404, detail="No source document is recorded for this candidate.")

    path = Path(document.original_path)
    if not path.exists() or not path.is_file():
        raise HTTPException(
            status_code=410,
            detail=f"The original file is no longer at {document.original_path}. It may have been moved or deleted.",
        )

    media_type, _ = mimetypes.guess_type(path.name)
    return FileResponse(
        path, media_type=media_type or "application/octet-stream", filename=document.filename
    )


@router.get("/{candidate_id}/text")
def cv_text(candidate_id: RowId, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Extracted plain text, for tracing an evidence quote back to the CV."""
    document = db.execute(
        select(SourceDocument)
        .join(Candidate, Candidate.source_document_id == SourceDocument.id)
        .where(Candidate.id == candidate_id)
    ).scalar_one_or_none()

    if document is None:
        raise HTTPException(status_code=404, detail="No source document is recorded for this candidate.")
    return {
        "candidate_id": candidate_id,
        "filename": document.filename,
        "characters": document.char_count,
        "extraction_method": document.extraction_method,
        "text": document.text_content or "",
    }


def _removal_note(result: Dict[str, Any]) -> str:
    """What happened to the files, in plain words."""
    parts = []
    if result["files_deleted"]:
        parts.append(f"Deleted from the CV folder: {', '.join(result['files_deleted'])}.")
    if result["files_kept"]:
        parts.append(
            f"Left where it is: {', '.join(result['files_kept'])}, in your own folder."
        )
    parts.append("A folder run will not add it back; upload it again to bring the candidate back.")
    return " ".join(parts)


@router.delete("/{candidate_id}")
def delete_candidate(candidate_id: RowId, db: Session = Depends(get_db)) -> ApiMessage:
    """Remove one candidate, everything read from their CV, and the files the app holds."""
    result = remove_candidates(db, [candidate_id])
    if not result["codes"]:
        raise HTTPException(status_code=404, detail=f"Candidate {candidate_id} does not exist.")
    db.commit()
    logger.info("Removed candidate %s", result["codes"][0])
    return ApiMessage(ok=True, message=f"{result['codes'][0]} was removed. {_removal_note(result)}")


@router.post("/bulk-remove")
def bulk_remove(request: RemoveCandidatesRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Remove the selected candidates and everything read from their CVs."""
    if not request.candidate_ids:
        raise HTTPException(status_code=400, detail="No candidates were selected.")
    result = remove_candidates(db, request.candidate_ids)
    db.commit()
    logger.info("Removed %d candidate(s): %s", len(result["codes"]), ", ".join(result["codes"]))
    return {
        "removed": len(result["codes"]),
        "candidate_codes": result["codes"],
        **{k: result[k] for k in ("files_deleted", "files_kept")},
        "message": f"{len(result['codes'])} candidate(s) removed. {_removal_note(result)}",
    }


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------

duplicates_router = APIRouter(prefix="/api/duplicates", tags=["duplicates"])


@duplicates_router.post("/scan")
def scan_duplicates(threshold: Optional[int] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    result = detect_duplicates(db, threshold)
    db.commit()
    result["note"] = "Nothing was deleted. Review each pair and confirm or dismiss it."
    return result


@duplicates_router.get("")
def get_duplicates(status: Optional[str] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return {"pairs": list_duplicates(db, status), "summary": duplicate_summary(db)}


@duplicates_router.post("/{pair_id}/review")
def review(
    pair_id: RowId, request: DuplicateReviewRequest, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    try:
        result = review_duplicate(db, pair_id, request.decision)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return result


# ---------------------------------------------------------------------------
# Saved filters
# ---------------------------------------------------------------------------

filters_router = APIRouter(prefix="/api/saved-filters", tags=["saved-filters"])


@filters_router.get("")
def list_saved(db: Session = Depends(get_db)) -> Dict[str, Any]:
    rows = db.execute(select(SavedFilter).order_by(SavedFilter.name)).scalars().all()
    return {
        "filters": [
            {
                "id": row.id,
                "name": row.name,
                "payload": row.payload,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@filters_router.post("")
def save_filter(request: SavedFilterRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    if not request.name.strip():
        raise HTTPException(status_code=400, detail="Give the saved filter a name.")

    existing = db.execute(
        select(SavedFilter).where(SavedFilter.name == request.name.strip())
    ).scalar_one_or_none()

    payload = {"filters": request.filters.model_dump(), "job_id": request.job_id}
    if existing:
        existing.payload = payload
        row = existing
    else:
        row = SavedFilter(name=request.name.strip()[:160], payload=payload)
        db.add(row)
    db.commit()
    return {"id": row.id, "name": row.name, "payload": row.payload}


@filters_router.delete("/{filter_id}")
def delete_filter(filter_id: RowId, db: Session = Depends(get_db)) -> ApiMessage:
    row = db.get(SavedFilter, filter_id)
    if row is None:
        raise HTTPException(status_code=404, detail="That saved filter does not exist.")
    name = row.name
    db.delete(row)
    db.commit()
    return ApiMessage(ok=True, message=f"Deleted saved filter '{name}'.")
