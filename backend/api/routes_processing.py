"""CV ingestion: folder scanning, batch processing, retry and reprocessing."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.api.schemas import (
    ApiMessage,
    ProcessRequest,
    ReprocessRequest,
    RowId,
    ScanRequest,
    WatchFolderRequest,
)
from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.core.security import sanitize_filename
from backend.database.session import get_db
from backend.models.entities import Candidate, LetterPairing, RemovedFile, SourceDocument
from backend.services.batch import runner
from backend.services.cv_parser.classify import maybe_a_letter_by_name
from backend.services.cv_parser.dispatcher import file_hash, scan_directory

router = APIRouter(prefix="/api/processing", tags=["processing"])
logger = get_logger(__name__)


@router.post("/scan")
def scan(request: ScanRequest) -> Dict[str, Any]:
    """Count the CV files in a folder before committing to processing."""
    try:
        result = scan_directory(request.directory, recursive=request.recursive)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    payload = result.to_dict()
    # The file list can be thousands long; the UI only needs a preview.
    payload["files"] = payload["files"][:200]
    payload["files_truncated"] = result.total > 200
    return payload


@router.post("/start")
def start(request: ProcessRequest) -> Dict[str, Any]:
    from backend.services.llm.factory import get_provider

    status = get_provider().health_check()
    if not status.available:
        raise HTTPException(
            status_code=503,
            detail=(
                f"The local model server is not reachable. {status.detail} "
                "Start it and try again, or change the base URL on the Settings page."
            ),
        )
    if status.model_present is False:
        raise HTTPException(
            status_code=503,
            detail=(
                f"The AI model '{status.model}' is not downloaded yet, so CVs cannot be read. "
                "Download it on the Settings page, under AI model, then start again."
            ),
        )

    try:
        return runner.start_job(request.directory, recursive=request.recursive, force=request.force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
def jobs(limit: int = 25) -> Dict[str, Any]:
    return {"jobs": runner.list_jobs(limit=limit), "latest": runner.latest_job()}


@router.get("/jobs/{job_id}")
def job(job_id: RowId, include_entries: bool = False) -> Dict[str, Any]:
    try:
        return runner.job_status(job_id, include_entries=include_entries)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/retry")
def retry(job_id: RowId) -> Dict[str, Any]:
    try:
        return runner.retry_failed(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: RowId) -> ApiMessage:
    if runner.cancel_job(job_id):
        return ApiMessage(ok=True, message="Processing stopped. The CV being read was put back in the queue; use Retry to pick it up again.")
    return ApiMessage(ok=False, message="That job is not running in this process.")


@router.post("/reprocess")
def reprocess(request: ReprocessRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Force a fresh extraction for named files or existing candidates."""
    paths: List[str] = list(request.paths)

    if request.candidate_ids:
        rows = db.execute(
            select(SourceDocument.original_path)
            .join(Candidate, Candidate.source_document_id == SourceDocument.id)
            .where(Candidate.id.in_(request.candidate_ids))
        ).scalars().all()
        paths.extend(p for p in rows if p)

    missing = [p for p in paths if not Path(p).exists()]
    paths = [p for p in paths if Path(p).exists()]

    if not paths:
        raise HTTPException(
            status_code=400,
            detail=(
                "None of the requested CV files are still on disk. "
                + (f"Missing: {', '.join(Path(m).name for m in missing[:5])}" if missing else "")
            ),
        )

    result = runner.reprocess_files(paths)
    result["missing_files"] = [Path(m).name for m in missing]
    return result


def _save_upload(content: bytes, filename: str, target: Path, settings) -> Path:
    """Write one uploaded file into the CV folder under a free name."""
    name = sanitize_filename(filename or "", "cv")
    allowed = {e if e.startswith(".") else f".{e}" for e in settings.processing.allowed_extensions}
    suffix = Path(name).suffix.lower()
    if suffix not in allowed:
        raise HTTPException(status_code=400, detail=f"{suffix or 'That file'} is not an accepted format.")
    if len(content) > settings.processing.max_file_mb * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"{name} is larger than the {settings.processing.max_file_mb} MB limit.")
    if not content:
        raise HTTPException(status_code=400, detail=f"{name} is empty.")

    destination, counter = target / name, 1
    while destination.exists():
        destination = target / f"{Path(name).stem}_{counter}{suffix}"
        counter += 1
    destination.write_bytes(content)
    return destination


@router.post("/upload-pair")
async def upload_pair(
    cv: UploadFile = File(..., description="The candidate's CV"),
    cover_letter: Optional[UploadFile] = File(None, description="Their cover letter"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Take one candidate's CV and cover letter together and process both.

    The letter is tied to this CV's candidate whatever it says, so a letter
    carrying no name or email still reaches the right person. The CV is read
    first; both run as an ordinary job, so progress shows as usual.
    """
    from backend.services.llm.factory import get_provider

    settings = get_settings()
    status = get_provider().health_check()
    if not status.available:
        raise HTTPException(
            status_code=503,
            detail=f"The local model server is not reachable. {status.detail} Start it and try again.",
        )

    target = Path(settings.storage.cv_directory) / "uploads"
    target.mkdir(parents=True, exist_ok=True)

    cv_path = _save_upload(await cv.read(), cv.filename or "", target, settings)
    paths = [str(cv_path)]
    letter_path = None
    if cover_letter is not None and cover_letter.filename:
        letter_path = _save_upload(await cover_letter.read(), cover_letter.filename, target, settings)
        paths.append(str(letter_path))

    hashes = [file_hash(Path(p)) for p in paths]
    # An earlier removal of either file must not make this upload a no-op.
    db.execute(delete(RemovedFile).where(RemovedFile.file_hash.in_(hashes)))
    if letter_path is not None:
        db.execute(delete(LetterPairing).where(LetterPairing.letter_hash == hashes[1]))
        db.add(LetterPairing(letter_hash=hashes[1], cv_hash=hashes[0]))
    db.commit()

    job = runner.start_files(paths, label="(upload)")
    what = f"Reading {cv_path.name}" + (
        f" and attaching {letter_path.name} to the same candidate." if letter_path else "."
    )
    return {
        **job,
        "cv": cv_path.name,
        "cover_letter": letter_path.name if letter_path else None,
        "message": (
            f"{what} Added to the run already in progress, which now has {job['total']} files."
            if job.get("joined") else what
        ),
    }


@router.post("/upload")
async def upload(files: List[UploadFile] = File(...), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Take a pile of CVs and cover letters and read them.

    Files are copied into the configured CV directory and never leave the
    machine. Any mixture and any order is accepted: the CVs are read first, and
    each letter is then attached to the candidate it belongs to - by email,
    phone, name, its own filename, the matching CV filename, or wording it
    shares with one stored CV. Uploading a CV that was removed earlier is taken
    as wanting it back.
    """
    from backend.services.llm.factory import get_provider

    settings = get_settings()
    status = get_provider().health_check()
    if not status.available:
        raise HTTPException(
            status_code=503,
            detail=(
                f"The local model server is not reachable, so nothing was uploaded. {status.detail} "
                "Start it and try again, or change the base URL on the Settings page."
            ),
        )
    if status.model_present is False:
        raise HTTPException(
            status_code=503,
            detail=(
                f"The AI model '{status.model}' is not downloaded yet, so CVs cannot be read. "
                "Download it on the Settings page, under AI model, then try again."
            ),
        )

    target = Path(settings.storage.cv_directory) / "uploads"
    target.mkdir(parents=True, exist_ok=True)

    allowed = {e if e.startswith(".") else f".{e}" for e in settings.processing.allowed_extensions}
    max_bytes = settings.processing.max_file_mb * 1024 * 1024

    saved: List[str] = []
    saved_paths: List[str] = []
    rejected: List[Dict[str, str]] = []
    uploaded_hashes: set = set()

    for upload_file in files:
        name = sanitize_filename(upload_file.filename or "", "cv")
        suffix = Path(name).suffix.lower()
        if suffix not in allowed:
            rejected.append({"filename": name, "reason": f"{suffix or 'no extension'} is not an accepted format."})
            continue

        content = await upload_file.read()
        if len(content) > max_bytes:
            rejected.append({"filename": name, "reason": f"Larger than the {settings.processing.max_file_mb} MB limit."})
            continue
        if not content:
            rejected.append({"filename": name, "reason": "The file is empty."})
            continue

        destination = target / name
        counter = 1
        while destination.exists():
            destination = target / f"{Path(name).stem}_{counter}{suffix}"
            counter += 1

        destination.write_bytes(content)
        saved.append(destination.name)
        saved_paths.append(str(destination))
        uploaded_hashes.add(hashlib.sha256(content).hexdigest())

    if uploaded_hashes:
        db.execute(delete(RemovedFile).where(RemovedFile.file_hash.in_(uploaded_hashes)))
        db.commit()

    if not saved:
        return {
            "directory": str(target),
            "saved": [],
            "saved_count": 0,
            "rejected": rejected,
            "started": False,
            "message": "No files were saved.",
        }

    job = runner.start_files(saved_paths, label="(upload)")
    letters = sum(1 for name in saved if maybe_a_letter_by_name(name))
    what = f"Reading {len(saved)} file(s)" + (
        f", including {letters} that look like cover letters." if letters else "."
    )
    return {
        **job,
        "directory": str(target),
        "saved": saved,
        "saved_count": len(saved),
        "rejected": rejected,
        "message": (
            f"{what} Added to the run already in progress, which now has {job['total']} files."
            if job.get("joined")
            else f"{what} Cover letters are matched to their CV automatically."
        ),
    }


# ---------------------------------------------------------------------------
# Folder auto-sync
# ---------------------------------------------------------------------------

watch_router = APIRouter(prefix="/api/watch", tags=["auto-sync"])


@watch_router.get("")
def watch_status() -> Dict[str, Any]:
    """Watched folders and whether the poll loop is running."""
    from backend.services.batch import watcher

    return watcher.status()


@watch_router.post("/folders")
def watch_folder(request: WatchFolderRequest) -> Dict[str, Any]:
    """Watch a folder and process CVs dropped into it automatically."""
    from backend.services.batch import watcher

    try:
        return watcher.add_folder(
            request.path,
            recursive=request.recursive,
            interval_seconds=request.interval_seconds,
            auto_score=request.auto_score,
            seed_existing=request.seed_existing,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@watch_router.delete("/folders/{folder_id}")
def unwatch_folder(folder_id: RowId) -> Dict[str, Any]:
    from backend.services.batch import watcher

    try:
        return watcher.remove_folder(folder_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@watch_router.post("/folders/{folder_id}/enabled")
def toggle_folder(folder_id: RowId, enabled: bool = True) -> Dict[str, Any]:
    from backend.services.batch import watcher

    try:
        return watcher.set_enabled(folder_id, enabled)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@watch_router.post("/poll")
def poll_now() -> Dict[str, Any]:
    """Check the watched folders immediately instead of waiting for the interval."""
    from backend.services.batch import watcher

    result = watcher.poll_once()
    result["message"] = (
        f"Queued {result['queued']} new file(s) for processing."
        if result["queued"]
        else "No new files since the last check."
    )
    return result


@watch_router.post("/stop")
def stop_watching() -> ApiMessage:
    from backend.services.batch import watcher

    stopped = watcher.stop()
    return ApiMessage(
        ok=True,
        message="Auto-sync stopped." if stopped else "Auto-sync was not running.",
    )


@watch_router.post("/start")
def start_watching() -> ApiMessage:
    from backend.services.batch import watcher

    started = watcher.start()
    return ApiMessage(
        ok=True,
        message=(
            "Auto-sync started."
            if started
            else "Auto-sync is already running, or no folder is being watched."
        ),
    )
