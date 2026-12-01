"""Folder auto-sync.

Polls watched folders and processes only files it has not seen before, so the
model is woken when a CV actually arrives and stays idle otherwise.

Polling rather than filesystem events: network shares and synced folders
(OneDrive, Dropbox) do not emit reliable events on Windows, and a poll every
minute is cheap because the check is a stat and a hash, not a model call.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from backend.core.logging_config import get_logger
from backend.core.security import is_safe_directory
from backend.database.session import session_scope
from backend.models.entities import AuditLog, JobDescription, SeenFile, WatchedFolder
from backend.services.batch import runner
from backend.services.cv_parser.dispatcher import file_hash, scan_directory

logger = get_logger(__name__)

# A file still being copied grows between stats. Wait until it has been quiet
# for this long before reading it, or we hash a half-written PDF.
SETTLE_SECONDS = 5.0

_thread: Optional[threading.Thread] = None
_stop = threading.Event()
_lock = threading.Lock()
_state: Dict[str, Any] = {
    "running": False,
    "last_poll_at": None,
    "last_error": None,
    "polls": 0,
    "files_queued_total": 0,
    "active_job_id": None,
}


# ---------------------------------------------------------------------------
# Folder registration
# ---------------------------------------------------------------------------

def add_folder(
    path: str,
    *,
    recursive: bool = True,
    interval_seconds: int = 60,
    auto_score: bool = True,
    seed_existing: bool = True,
) -> Dict[str, Any]:
    """Start watching a folder.

    ``seed_existing`` marks everything already there as seen, so turning the
    watcher on does not reprocess a folder that is already in the database.
    """
    ok, resolved = is_safe_directory(path)
    if not ok:
        raise ValueError(resolved)

    with session_scope() as session:
        existing = session.execute(
            select(WatchedFolder).where(WatchedFolder.path == resolved)
        ).scalar_one_or_none()

        folder = existing or WatchedFolder(path=resolved)
        folder.recursive = recursive
        folder.interval_seconds = max(15, int(interval_seconds))
        folder.auto_score = auto_score
        folder.enabled = True
        folder.last_error = None
        if existing is None:
            session.add(folder)
        session.flush()
        folder_id = folder.id

        seeded = 0
        if seed_existing and existing is None:
            seeded = _seed_folder(session, folder)

        session.add(
            AuditLog(
                entity_type="watched_folder",
                entity_id=folder_id,
                action="added",
                detail={"path": resolved, "seeded": seeded, "interval": folder.interval_seconds},
            )
        )

    start()
    logger.info("Watching %s every %ds (%d existing file(s) marked as seen)", resolved, interval_seconds, seeded)
    return {
        "id": folder_id,
        "path": resolved,
        "seeded_existing": seeded,
        "interval_seconds": max(15, int(interval_seconds)),
        "message": (
            f"Watching {resolved}. "
            + (
                f"{seeded} file(s) already there were marked as seen and will not be reprocessed."
                if seeded
                else "New CVs dropped in here will be processed automatically."
            )
        ),
    }


def _seed_folder(session, folder: WatchedFolder) -> int:
    """Record everything currently in the folder as already handled."""
    try:
        scan = scan_directory(folder.path, recursive=folder.recursive)
    except ValueError:
        return 0

    count = 0
    for entry in scan.files:
        try:
            digest = file_hash(entry.path)
        except OSError:
            continue
        session.add(
            SeenFile(
                folder_id=folder.id,
                path=str(entry.path),
                filename=entry.filename,
                file_hash=digest,
                size_bytes=entry.size_bytes,
                modified_at=entry.path.stat().st_mtime,
                status="seeded",
            )
        )
        count += 1
    folder.files_seen = count
    folder.last_scanned_at = datetime.now(timezone.utc)
    session.flush()
    return count


def remove_folder(folder_id: int) -> Dict[str, Any]:
    with session_scope() as session:
        folder = session.get(WatchedFolder, folder_id)
        if folder is None:
            raise ValueError(f"Watched folder {folder_id} does not exist.")
        path = folder.path
        session.delete(folder)
    logger.info("Stopped watching %s", path)
    return {"ok": True, "message": f"Stopped watching {path}."}


def set_enabled(folder_id: int, enabled: bool) -> Dict[str, Any]:
    with session_scope() as session:
        folder = session.get(WatchedFolder, folder_id)
        if folder is None:
            raise ValueError(f"Watched folder {folder_id} does not exist.")
        folder.enabled = enabled
        path = folder.path
    if enabled:
        start()
    return {"ok": True, "enabled": enabled, "message": f"{'Resumed' if enabled else 'Paused'} watching {path}."}


# ---------------------------------------------------------------------------
# Polling
# ---------------------------------------------------------------------------

def _new_files(session, folder: WatchedFolder) -> List[Path]:
    """Files in the folder that have not been processed before.

    A file is new if its (path, hash) pair is unknown, so editing a CV in place
    re-queues it while an untouched file is ignored forever.
    """
    try:
        scan = scan_directory(folder.path, recursive=folder.recursive)
    except ValueError as exc:
        folder.last_error = str(exc)
        return []

    folder.last_error = None
    known = {
        (row.path, row.file_hash)
        for row in session.execute(
            select(SeenFile).where(SeenFile.folder_id == folder.id)
        ).scalars()
    }

    now = time.time()
    fresh: List[Path] = []

    for entry in scan.files:
        try:
            stat = entry.path.stat()
        except OSError:
            continue

        # Skip a file that is still being written.
        if now - stat.st_mtime < SETTLE_SECONDS:
            continue

        try:
            digest = file_hash(entry.path)
        except OSError:
            continue

        if (str(entry.path), digest) in known:
            continue

        session.add(
            SeenFile(
                folder_id=folder.id,
                path=str(entry.path),
                filename=entry.filename,
                file_hash=digest,
                size_bytes=stat.st_size,
                modified_at=stat.st_mtime,
                status="queued",
            )
        )
        fresh.append(entry.path)

    folder.last_scanned_at = datetime.now(timezone.utc)
    folder.files_seen = len(scan.files)
    return fresh


def poll_once() -> Dict[str, Any]:
    """Check every enabled folder once. Returns what it queued."""
    queued: List[str] = []
    folder_results: List[Dict[str, Any]] = []
    auto_score = False

    with session_scope() as session:
        folders = list(
            session.execute(
                select(WatchedFolder).where(WatchedFolder.enabled.is_(True))
            ).scalars().all()
        )

        for folder in folders:
            due = True
            if folder.last_scanned_at is not None:
                last = folder.last_scanned_at
                last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
                due = (datetime.now(timezone.utc) - last).total_seconds() >= folder.interval_seconds
            if not due:
                continue

            fresh = _new_files(session, folder)
            if fresh:
                folder.files_queued = (folder.files_queued or 0) + len(fresh)
                folder.last_triggered_at = datetime.now(timezone.utc)
                auto_score = auto_score or folder.auto_score
                queued.extend(str(p) for p in fresh)

            folder_results.append(
                {"id": folder.id, "path": folder.path, "new_files": len(fresh)}
            )

    if not queued:
        return {"queued": 0, "folders": folder_results, "job_id": None}

    # One job per poll, covering every folder's new files.
    logger.info("Auto-sync found %d new file(s); starting processing.", len(queued))
    result = runner.reprocess_files(queued)
    job_id = result["job_id"]

    with session_scope() as session:
        session.add(
            AuditLog(
                entity_type="watched_folder",
                entity_id=None,
                action="auto_sync_triggered",
                detail={"files": len(queued), "job_id": job_id, "auto_score": auto_score},
            )
        )

    _state["active_job_id"] = job_id
    _state["files_queued_total"] += len(queued)

    if auto_score:
        threading.Thread(
            target=_score_when_done, args=(job_id,), name=f"autoscore-{job_id}", daemon=True
        ).start()

    return {"queued": len(queued), "folders": folder_results, "job_id": job_id}


def _score_when_done(job_id: int, timeout_seconds: int = 7200) -> None:
    """Rescore the active job description once processing finishes.

    Without this the dashboard would show new candidates with no score until
    the recruiter manually pressed Score.
    """
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if _stop.wait(10):
            return
        try:
            status = runner.job_status(job_id)
        except ValueError:
            return
        if status["status"] in ("completed", "cancelled"):
            break
    else:
        logger.warning("Auto-score gave up waiting for job %d.", job_id)
        return

    try:
        with session_scope() as session:
            job = session.execute(
                select(JobDescription).where(JobDescription.is_active.is_(True))
            ).scalar_one_or_none()
            if job is None:
                return
            from backend.services.matching.service import score_all_candidates

            result = score_all_candidates(session, job)
        logger.info(
            "Auto-sync rescored %d candidate(s) against '%s'.",
            result["candidates_scored"], result["job_name"],
        )
    except Exception:  # noqa: BLE001 - a scoring failure must not kill the watcher
        logger.exception("Auto-score failed after job %d", job_id)


def _loop() -> None:
    logger.info("Folder auto-sync started.")
    _state["running"] = True
    while not _stop.is_set():
        try:
            result = poll_once()
            _state["last_poll_at"] = datetime.now(timezone.utc).isoformat()
            _state["polls"] += 1
            _state["last_error"] = None
            if result["queued"]:
                # Give the batch room before looking again, or a large drop
                # would be split across several jobs.
                _stop.wait(30)
        except Exception as exc:  # noqa: BLE001 - the watcher must survive anything
            logger.exception("Auto-sync poll failed")
            _state["last_error"] = str(exc)
        _stop.wait(15)
    _state["running"] = False
    logger.info("Folder auto-sync stopped.")


def start() -> bool:
    """Start the poll loop if any folder is enabled and it is not already running."""
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return False
        with session_scope() as session:
            enabled = session.execute(
                select(WatchedFolder).where(WatchedFolder.enabled.is_(True)).limit(1)
            ).scalar_one_or_none()
        if enabled is None:
            return False

        _stop.clear()
        _thread = threading.Thread(target=_loop, name="folder-watcher", daemon=True)
        _thread.start()
        return True


def stop() -> bool:
    global _thread
    with _lock:
        if _thread is None or not _thread.is_alive():
            return False
        _stop.set()
        _thread = None
        return True


def status() -> Dict[str, Any]:
    with session_scope() as session:
        folders = [
            {
                "id": f.id,
                "path": f.path,
                "enabled": f.enabled,
                "recursive": f.recursive,
                "interval_seconds": f.interval_seconds,
                "auto_score": f.auto_score,
                "files_seen": f.files_seen,
                "files_queued": f.files_queued,
                "last_scanned_at": f.last_scanned_at.isoformat() if f.last_scanned_at else None,
                "last_triggered_at": f.last_triggered_at.isoformat() if f.last_triggered_at else None,
                "last_error": f.last_error,
            }
            for f in session.execute(
                select(WatchedFolder).order_by(WatchedFolder.id)
            ).scalars()
        ]

    active_job = None
    if _state["active_job_id"]:
        try:
            active_job = runner.job_status(_state["active_job_id"])
        except ValueError:
            active_job = None

    return {
        "running": _state["running"] and _thread is not None and _thread.is_alive(),
        "folders": folders,
        "last_poll_at": _state["last_poll_at"],
        "last_error": _state["last_error"],
        "polls": _state["polls"],
        "files_queued_total": _state["files_queued_total"],
        "active_job": active_job,
        "settle_seconds": SETTLE_SECONDS,
    }
