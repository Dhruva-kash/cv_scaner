"""Dashboard analytics and Excel export routes."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.api.schemas import (
    CompareRequest,
    DashboardRequest,
    ExportRequest,
    OptionalRowId,
)
from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.core.security import PathSecurityError, resolve_within, sanitize_filename
from backend.database.session import get_db
from backend.services.ats.analytics import dashboard as build_dashboard
from backend.services.excel.export_service import export_candidates, list_exports
from backend.services.matching.service import get_active_job

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
logger = get_logger(__name__)


def _resolve_job_id(db: Session, job_id: Optional[int]) -> Optional[int]:
    if job_id is not None:
        return job_id
    active = get_active_job(db)
    return active.id if active else None


@router.post("")
def dashboard(request: DashboardRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return build_dashboard(db, request.filters, _resolve_job_id(db, request.job_id))


@router.get("")
def dashboard_default(job_id: OptionalRowId = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    from backend.schemas.jd import SearchFilters

    return build_dashboard(db, SearchFilters(), _resolve_job_id(db, job_id))


exports_router = APIRouter(prefix="/api/exports", tags=["exports"])


@exports_router.post("")
def create_export(request: ExportRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    if request.scope not in {"all", "filtered", "shortlist", "selection"}:
        raise HTTPException(
            status_code=400, detail="Scope must be 'all', 'filtered', 'shortlist' or 'selection'."
        )

    job_id = _resolve_job_id(db, request.job_id)
    try:
        result = export_candidates(
            db,
            scope=request.scope,
            filters=request.filters,
            candidate_ids=request.candidate_ids,
            job_id=job_id,
            filename=request.filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.commit()
    result["download_url"] = f"/api/exports/download/{result['file']}"
    return result


@exports_router.post("/compare")
def export_comparison(request: CompareRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    from backend.services.matching.candidate_service import compare_candidates
    from backend.services.excel.compare_export import build_compare_workbook

    job_id = _resolve_job_id(db, request.job_id)
    data = compare_candidates(db, request.candidate_ids, job_id)
    path = build_compare_workbook(data)
    db.commit()
    return {
        "file": path.name,
        "download_url": f"/api/exports/download/{path.name}",
        "candidates": len(data["candidates"]),
    }


@exports_router.get("")
def get_exports(db: Session = Depends(get_db)) -> Dict[str, Any]:
    files = list_exports(db)
    for entry in files:
        entry["download_url"] = f"/api/exports/download/{entry['file']}"
    return {"exports": files, "directory": get_settings().storage.export_directory}


@exports_router.get("/download/{filename}")
def download(filename: str) -> FileResponse:
    """Serve an export.

    The filename is sanitised and re-resolved inside the export directory, so a
    crafted name cannot walk out of it.
    """
    export_dir = Path(get_settings().storage.export_directory)
    safe_name = sanitize_filename(filename)

    try:
        path = resolve_within(export_dir, safe_name)
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail="Invalid export filename.") from exc

    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail=f"Export '{safe_name}' was not found.")

    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=path.name,
    )


@exports_router.delete("/{filename}")
def delete_export(filename: str) -> Dict[str, Any]:
    export_dir = Path(get_settings().storage.export_directory)
    safe_name = sanitize_filename(filename)
    try:
        path = resolve_within(export_dir, safe_name)
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail="Invalid export filename.") from exc

    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Export '{safe_name}' was not found.")

    path.unlink()
    return {"ok": True, "message": f"Deleted {safe_name}."}
