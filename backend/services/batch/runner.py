"""Batch CV processing (requirement 8).

The controlling rule: one failed CV never stops the batch. Each file runs in its
own database session and its own try/except, so a parse error, an invalid model
response or a disappearing file is recorded against that file and the worker
moves to the next one.

Progress is polled through ``job_status``, which reads the counters the workers
commit as they go.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import func, select, update

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.core.power import keep_awake
from backend.database.session import session_scope
from backend.models.entities import AuditLog, Candidate, ProcessingJob, ProcessingLog
from backend.services.cv_parser.classify import maybe_a_letter_by_name, named_as_cover_letter
from backend.services.cv_parser.dispatcher import scan_directory
from backend.services.extraction.cover_letters import attach_pending_letters
from backend.services.extraction.outcomes import ExtractionError
from backend.services.extraction.pipeline import process_cv_file

logger = get_logger(__name__)

# Jobs currently running in this process, so the API can request cancellation.
_active_jobs: Dict[int, threading.Event] = {}
# Whether each running job re-extracts files already in the database.
_active_force: Dict[int, bool] = {}
_active_lock = threading.Lock()


def create_job(directory: str, files: Sequence[Path], model: str) -> int:
    """Register a processing job and queue one log row per file."""
    with session_scope() as session:
        job = ProcessingJob(
            directory=directory,
            status="queued",
            total_files=len(files),
            model=model,
        )
        session.add(job)
        session.flush()

        for path in files:
            session.add(
                ProcessingLog(
                    job_id=job.id,
                    filename=path.name,
                    file_path=str(path),
                    status="pending",
                    model=model,
                )
            )
        session.flush()
        return job.id


# After this many files in a row fail because the model server cannot be
# reached, the batch pauses instead of failing every remaining CV.
UNREACHABLE_PAUSE_AFTER = 3


def _server_unreachable(exc: BaseException) -> bool:
    """True when a failure means the model server is down or not answering, not a bad CV."""
    from backend.services.llm.base import LLMUnavailableError

    seen: Optional[BaseException] = exc
    while seen is not None:
        if isinstance(seen, LLMUnavailableError):
            return True
        seen = seen.__cause__
    return False


def _process_one(
    job_id: int, log_id: int, path: Path, force: bool, cancel: Optional[threading.Event] = None
) -> str:
    """Run one file in an isolated session. Never raises.

    Returns the file's status, "cancelled" when the job was stopped part-way, or
    "unreachable" for a failure caused by the model server rather than the file.
    """
    def stopped() -> bool:
        return bool(cancel is not None and cancel.is_set())

    started = datetime.now(timezone.utc)
    settings = get_settings().processing
    attempts_allowed = max(1, settings.retry_count + 1)
    last_error: Optional[str] = None
    last_stage = "unknown"
    unreachable = False

    for attempt in range(1, attempts_allowed + 1):
        try:
            with session_scope() as session:
                entry = session.get(ProcessingLog, log_id)
                if entry is not None:
                    entry.status = "processing"
                    entry.started_at = started
                    entry.attempts = attempt

            with session_scope() as session:
                outcome = process_cv_file(session, path, force_reprocess=force)

                entry = session.get(ProcessingLog, log_id)
                if entry is not None:
                    entry.status = outcome.status
                    entry.stage = outcome.stage
                    entry.candidate_id = outcome.candidate_id
                    entry.candidate_code = outcome.candidate_code
                    entry.model = outcome.model or entry.model
                    entry.extraction_version = get_settings().extraction_version
                    entry.duration_ms = outcome.duration_ms
                    entry.attempts = attempt
                    entry.completed_at = datetime.now(timezone.utc)
                    entry.error = "; ".join(outcome.warnings)[:2000] if outcome.warnings else None

            _bump(job_id, outcome.status)
            return outcome.status

        except ExtractionError as exc:
            if stopped():
                break  # the call was cut short on purpose; not this file's fault
            last_error, last_stage = str(exc), exc.stage
            unreachable = _server_unreachable(exc)
            # A parse failure will not resolve itself on a retry; an LLM failure might.
            if exc.stage == "parse" or attempt >= attempts_allowed:
                break
            logger.info("Retrying %s after %s failure (attempt %d)", path.name, exc.stage, attempt + 1)
            time.sleep(1.0)

        except Exception as exc:  # noqa: BLE001 - a batch must survive anything
            if stopped():
                break
            last_error, last_stage = f"{type(exc).__name__}: {exc}", "unexpected"
            logger.exception("Unexpected failure processing %s", path.name)
            break

    if stopped():
        # Stopping is not a failure: the file waits in the queue, ready for Retry.
        with session_scope() as session:
            entry = session.get(ProcessingLog, log_id)
            if entry is not None:
                entry.status = "cancelled"
                entry.stage = "cancelled"
                entry.error = "Stopped when the job was cancelled. Retry to read it again."
                entry.completed_at = datetime.now(timezone.utc)
        logger.info("Stopped reading %s", path.name)
        return "cancelled"

    with session_scope() as session:
        entry = session.get(ProcessingLog, log_id)
        if entry is not None:
            entry.status = "failed"
            entry.stage = last_stage
            entry.error = (last_error or "Unknown error")[:2000]
            entry.completed_at = datetime.now(timezone.utc)
            entry.attempts = attempts_allowed

    logger.warning("Failed: %s (%s) - %s", path.name, last_stage, (last_error or "")[:160])
    _bump(job_id, "failed")
    return "unreachable" if unreachable else "failed"


def _bump(job_id: int, status: str) -> None:
    """Increment the job counters in one atomic UPDATE.

    Reading the counters and writing them back lost increments whenever two
    workers finished together, so a finished job could show 34 of 37 files.
    A cover letter that was stored is a success for its file, not a failure.
    """
    column = {
        "success": ProcessingJob.successful,
        "cover_letter": ProcessingJob.successful,
        "skipped": ProcessingJob.skipped,
    }.get(status, ProcessingJob.failed)
    with session_scope() as session:
        session.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == job_id)
            .values({ProcessingJob.processed: ProcessingJob.processed + 1, column: column + 1})
        )


def run_job(job_id: int, force: bool = False) -> Dict[str, Any]:
    """Execute a queued job to completion. Blocking; call it on a worker thread.

    Windows is asked not to sleep for as long as the job runs. A pile of CVs is
    hours of work and none of it looks like activity to the power manager - no
    key press, no mouse move, just a long wait on the model - so an idle-sleep
    timer would otherwise stop the run part way through. The hold is released
    however the job ends, a cancel and an exception included.
    """
    with keep_awake(f"Local ATS is reading CVs (job {job_id})"):
        return _run_job(job_id, force)


def _run_job(job_id: int, force: bool) -> Dict[str, Any]:
    cancel = threading.Event()
    with _active_lock:
        _active_jobs[job_id] = cancel
        _active_force[job_id] = force

    settings = get_settings().processing
    concurrency = max(1, settings.concurrency)

    with session_scope() as session:
        job = session.get(ProcessingJob, job_id)
        if job is None:
            raise ValueError(f"Processing job {job_id} does not exist")
        job.status = "running"
        job.started_at = datetime.now(timezone.utc)

    entries = _pending_entries(job_id)
    logger.info("Job %d started: %d file(s), concurrency %d", job_id, len(entries), concurrency)
    completed = 0
    streak = {"unreachable": 0}
    streak_lock = threading.Lock()
    pause: Dict[str, str] = {}

    def work(log_id: int, path: Path) -> str:
        # Checked here, in the worker, so no new file starts once the job is
        # cancelled or paused; the main loop would only notice a file later.
        if cancel.is_set():
            return "not_started"
        status = _process_one(job_id, log_id, path, force, cancel)
        with streak_lock:
            streak["unreachable"] = streak["unreachable"] + 1 if status == "unreachable" else 0
            if streak["unreachable"] >= UNREACHABLE_PAUSE_AFTER and not cancel.is_set():
                pause["reason"] = (
                    f"The model server stopped responding, so the batch was paused after "
                    f"{UNREACHABLE_PAUSE_AFTER} CVs in a row failed. Start the model server "
                    "(for example Ollama) and click Retry to process the rest."
                )
                logger.warning("Job %d paused: %s", job_id, pause["reason"])
                cancel.set()
        return status

    try:
        while entries:
            with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="cv") as pool:
                futures = {pool.submit(work, log_id, path): path for log_id, path in entries}
                for future in as_completed(futures):
                    path = futures[future]
                    try:
                        status = future.result()
                    except Exception:  # noqa: BLE001 - already recorded per file
                        status = "failed"
                        logger.exception("Worker raised for %s", path.name)
                    if status in ("not_started", "cancelled"):
                        continue
                    completed += 1

                    with session_scope() as session:
                        job = session.get(ProcessingJob, job_id)
                        if job is not None:
                            job.current_file = path.name

                    if status == "success":
                        # A letter read earlier in this run now has its candidate.
                        try:
                            with session_scope() as session:
                                attach_pending_letters(session)
                        except Exception as exc:  # noqa: BLE001 - the file itself is done
                            logger.warning("Could not attach pending cover letters: %s", exc)

                    if cancel.is_set():
                        logger.info("Job %d cancelled after %d file(s)", job_id, completed)
                        for pending in futures:
                            pending.cancel()
                        break
            if cancel.is_set():
                break
            # Anything added while this round ran, in the same handshake that
            # closes the job, so nothing can be added to a job just finishing.
            with _active_lock:
                entries = _pending_entries(job_id)
                if not entries:
                    _active_jobs.pop(job_id, None)
                    _active_force.pop(job_id, None)
            if entries:
                logger.info("Job %d picked up %d file(s) added while it ran", job_id, len(entries))
    finally:
        with _active_lock:
            _active_jobs.pop(job_id, None)
            _active_force.pop(job_id, None)

    # A default in case the job row is gone by now (a reset database, a deleted
    # job): the run is over either way, and the lines below must not raise.
    summary: Dict[str, Any] = {
        "job_id": job_id,
        "status": "cancelled" if cancel.is_set() else "completed",
        "successful": 0,
        "failed": 0,
        "skipped": 0,
    }

    with session_scope() as session:
        if cancel.is_set():
            # Files the job never reached would otherwise read "pending" forever.
            session.execute(
                update(ProcessingLog)
                .where(ProcessingLog.job_id == job_id, ProcessingLog.status == "pending")
                .values(status="cancelled", error=(
                    "Not processed: the batch was paused because the model server stopped responding."
                    if pause else "Not processed: the job was cancelled first."
                ))
            )
        job = session.get(ProcessingJob, job_id)
        if job is not None:
            job.status = "cancelled" if cancel.is_set() else "completed"
            job.error = pause.get("reason")
            job.finished_at = datetime.now(timezone.utc)
            job.current_file = None
            session.add(
                AuditLog(
                    entity_type="processing_job",
                    entity_id=job_id,
                    action=job.status,
                    detail={
                        "total": job.total_files,
                        "successful": job.successful,
                        "failed": job.failed,
                        "skipped": job.skipped,
                        "model": job.model,
                    },
                )
            )
            summary = _job_dict(job)

    # Letters read before their CV now have someone to attach to.
    try:
        with session_scope() as session:
            attached = attach_pending_letters(session)
        if attached:
            logger.info(
                "Attached %d cover letter(s) whose CV was read in this job: %s",
                len(attached), ", ".join(f"{a['filename']} -> {a['candidate_code']}" for a in attached),
            )
    except Exception as exc:  # noqa: BLE001 - the job itself is finished
        logger.warning("Could not attach pending cover letters: %s", exc)

    logger.info(
        "Job %d %s: %d successful, %d failed, %d skipped",
        job_id, summary["status"], summary["successful"], summary["failed"], summary["skipped"],
    )
    return summary


def release_orphaned_jobs() -> List[str]:
    """Close jobs left running when the application last stopped.

    A job only exists while the process that started it runs. After a restart
    its row still says "running" and the Processing panel shows a run nothing is
    working on, with a file stuck on "processing". Those files are put back as
    cancelled and the job is closed. Called at startup, before any worker of
    this process exists.

    Returns the files those runs had not finished, so the caller can pick them
    up again: a recruiter who closed the window by accident should not lose the
    rest of the pile.
    """
    with session_scope() as session:
        jobs = list(
            session.execute(
                select(ProcessingJob).where(ProcessingJob.status.in_(("running", "queued")))
            ).scalars()
        )
        unfinished: List[str] = []
        for job in jobs:
            entries = session.execute(
                select(ProcessingLog).where(
                    ProcessingLog.job_id == job.id,
                    ProcessingLog.status.in_(("pending", "processing")),
                )
            ).scalars()
            for entry in entries:
                if entry.file_path:
                    unfinished.append(entry.file_path)
                entry.status = "cancelled"
                entry.error = "Not processed: the application was closed while this run was going."

            job.status = "cancelled"
            job.error = (
                "The application was closed while this run was going. "
                "The files it did not finish are picked up again on the next start."
            )
            job.finished_at = datetime.now(timezone.utc)
            job.current_file = None
        return unfinished


def running_job_ids() -> List[int]:
    """Jobs working in this process right now."""
    with _active_lock:
        return [job_id for job_id, cancel in _active_jobs.items() if not cancel.is_set()]


def _pending_entries(job_id: int) -> List[tuple]:
    """Files of this job still waiting, as ``(log id, path)``.

    Only "pending". A failed file is finished, not waiting: it used to be
    listed here too, and because the main loop re-reads this after every round
    to pick up files added while it ran, a file that could never succeed - a
    corrupt PDF, a response the model never gets right - was handed back as if
    it had just arrived, for ever. The job never ended and the pile never
    moved. Reattempting a failure is deliberate, through Retry, which puts the
    entries back to "pending" first.
    """
    with session_scope() as session:
        return [
            (entry.id, Path(entry.file_path))
            for entry in session.execute(
                select(ProcessingLog).where(
                    ProcessingLog.job_id == job_id,
                    ProcessingLog.status == "pending",
                )
            ).scalars()
            if entry.file_path
        ]


def _queue_files(paths: Sequence[Path], label: str, force: bool) -> Dict[str, Any]:
    """Start a job for these files, or add them to the run already going.

    A second upload used to start a rival job: both fought over the model and
    the page only showed the newer one, so the first looked abandoned. New
    files now join the running job and appear in the same queue.
    """
    model = get_settings().llm.model
    with _active_lock:
        joined = next(
            (jid for jid, cancel in _active_jobs.items()
             if not cancel.is_set() and _active_force.get(jid) == force),
            None,
        )
        if joined is not None:
            with session_scope() as session:
                job = session.get(ProcessingJob, joined)
                for path in paths:
                    session.add(ProcessingLog(job_id=joined, filename=path.name, file_path=str(path),
                                              status="pending", model=model))
                job.total_files += len(paths)
                total = job.total_files
            logger.info("Added %d file(s) to job %d, already running", len(paths), joined)
            return {"job_id": joined, "added": len(paths), "total": total, "joined": True, "started": True}

    job_id = create_job(label, list(paths), model)
    threading.Thread(target=run_job, args=(job_id, force), name=f"job-{job_id}", daemon=True).start()
    return {"job_id": job_id, "added": len(paths), "total": len(paths), "joined": False, "started": True}


def cvs_first(paths: Sequence[Any]) -> List[Path]:
    """Order a mixed pile so CVs are read before cover letters.

    A letter read before its CV has nobody to attach to, so it waits for the
    sweep afterwards; reading the CVs first means the pairing happens straight
    away. The filename hint is deliberately loose ("cl2.pdf", "soknad.pdf") - if
    it is wrong the only cost is the order, since the document's own content
    decides what it is.
    """
    files = [Path(p) for p in paths]
    return sorted(files, key=lambda p: (maybe_a_letter_by_name(p.name), named_as_cover_letter(p.name)))


def start_job(directory: str, recursive: bool = True, force: bool = False) -> Dict[str, Any]:
    """Scan a folder and start processing it on a background thread."""
    scan = scan_directory(directory, recursive=recursive)
    if not scan.files:
        raise ValueError(
            f"No readable CV files were found in {scan.directory}. "
            f"{len(scan.skipped)} file(s) were skipped."
        )

    result = _queue_files(cvs_first(f.path for f in scan.files), scan.directory, force)
    return {**result, "scan": scan.to_dict()}


def start_files(paths: Sequence[str], label: str = "(files)") -> Dict[str, Any]:
    """Run these files, CVs first, joining a run already in progress."""
    if not paths:
        raise ValueError("No files were given.")
    return _queue_files(cvs_first(paths), label, force=False)


def retry_failed(job_id: int) -> Dict[str, Any]:
    """Re-queue the failed entries of a job, and those a cancel skipped, and run them."""
    with session_scope() as session:
        job = session.get(ProcessingJob, job_id)
        if job is None:
            raise ValueError(f"Processing job {job_id} does not exist")

        entries = list(
            session.execute(
                select(ProcessingLog).where(
                    ProcessingLog.job_id == job_id, ProcessingLog.status.in_(("failed", "cancelled"))
                )
            ).scalars()
        )
        if not entries:
            return {"job_id": job_id, "retried": 0, "message": "No failed files to retry."}

        # Only failures were counted; cancelled files never reached the counters.
        failed = sum(1 for entry in entries if entry.status == "failed")
        for entry in entries:
            entry.status = "pending"
            entry.error = None
            entry.stage = None

        # Roll the counters back for the files being reattempted.
        job.processed = max(0, job.processed - failed)
        job.failed = max(0, job.failed - failed)
        job.status = "queued"
        job.finished_at = None
        job.cancel_requested = False
        count = len(entries)

    thread = threading.Thread(target=run_job, args=(job_id, True), name=f"retry-{job_id}", daemon=True)
    thread.start()
    return {"job_id": job_id, "retried": count, "started": True}


def reprocess_files(paths: Sequence[str]) -> Dict[str, Any]:
    """Force a fresh extraction for specific files, bypassing the hash skip."""
    valid = [Path(p) for p in paths if Path(p).exists()]
    if not valid:
        raise ValueError("None of the supplied files exist on disk.")

    model = get_settings().llm.model
    job_id = create_job("(reprocess)", valid, model)
    thread = threading.Thread(target=run_job, args=(job_id, True), name=f"reprocess-{job_id}", daemon=True)
    thread.start()
    return {"job_id": job_id, "files": len(valid), "started": True}


def cancel_job(job_id: int) -> bool:
    """Stop a running job now, including the CV being read.

    Setting the flag alone only kept the next file from starting: the CV already
    with the model ran on for minutes. The call in progress is cut short too, and
    that file goes back to the queue rather than counting as a failure.
    """
    from backend.services.llm.factory import abort_in_flight

    with _active_lock:
        event = _active_jobs.get(job_id)
    if event is None:
        return False
    event.set()
    abort_in_flight()
    with session_scope() as session:
        job = session.get(ProcessingJob, job_id)
        if job is not None:
            job.cancel_requested = True
    return True


def _job_dict(job: ProcessingJob) -> Dict[str, Any]:
    remaining = max(0, job.total_files - job.processed)
    percent = round((job.processed / job.total_files) * 100, 1) if job.total_files else 0.0
    elapsed = None
    if job.started_at:
        end = job.finished_at or datetime.now(timezone.utc)
        start = job.started_at if job.started_at.tzinfo else job.started_at.replace(tzinfo=timezone.utc)
        end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
        elapsed = round((end - start).total_seconds(), 1)

    eta = None
    if elapsed and job.processed and remaining:
        eta = round((elapsed / job.processed) * remaining, 1)

    return {
        "job_id": job.id,
        "status": job.status,
        "directory": job.directory,
        "total": job.total_files,
        "processed": job.processed,
        "successful": job.successful,
        "failed": job.failed,
        "skipped": job.skipped,
        "remaining": remaining,
        "percent": percent,
        "model": job.model,
        "current_file": job.current_file,
        "elapsed_seconds": elapsed,
        "eta_seconds": eta,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "cancel_requested": job.cancel_requested,
        "error": job.error,
    }


def job_status(job_id: int, include_entries: bool = False, entry_limit: int = 400) -> Dict[str, Any]:
    with session_scope() as session:
        job = session.get(ProcessingJob, job_id)
        if job is None:
            raise ValueError(f"Processing job {job_id} does not exist")
        payload = _job_dict(job)

        if include_entries:
            entries = session.execute(
                select(ProcessingLog)
                .where(ProcessingLog.job_id == job_id)
                .order_by(ProcessingLog.id)
                .limit(entry_limit)
            ).scalars()
            payload["entries"] = [_entry_dict(e) for e in entries]

        payload["failures"] = [
            _entry_dict(e)
            for e in session.execute(
                select(ProcessingLog)
                .where(ProcessingLog.job_id == job_id, ProcessingLog.status == "failed")
                .limit(100)
            ).scalars()
        ]
        return payload


def _entry_dict(entry: ProcessingLog) -> Dict[str, Any]:
    return {
        "id": entry.id,
        "filename": entry.filename,
        "file_path": entry.file_path,
        "candidate_id": entry.candidate_id,
        "candidate_code": entry.candidate_code,
        "status": entry.status,
        "stage": entry.stage,
        "error": entry.error,
        "model": entry.model,
        "extraction_version": entry.extraction_version,
        "attempts": entry.attempts,
        "duration_ms": entry.duration_ms,
        "started_at": entry.started_at.isoformat() if entry.started_at else None,
        "completed_at": entry.completed_at.isoformat() if entry.completed_at else None,
    }


def list_jobs(limit: int = 25) -> List[Dict[str, Any]]:
    with session_scope() as session:
        jobs = session.execute(
            select(ProcessingJob).order_by(ProcessingJob.id.desc()).limit(limit)
        ).scalars()
        return [_job_dict(job) for job in jobs]


def latest_job() -> Optional[Dict[str, Any]]:
    with session_scope() as session:
        job = session.execute(
            select(ProcessingJob).order_by(ProcessingJob.id.desc()).limit(1)
        ).scalar_one_or_none()
        return _job_dict(job) if job else None


def processing_overview() -> Dict[str, Any]:
    """Counts used by the dashboard's processing tile."""
    with session_scope() as session:
        total_candidates = session.execute(select(func.count(Candidate.id))).scalar() or 0
        failed_entries = session.execute(
            select(func.count(ProcessingLog.id)).where(ProcessingLog.status == "failed")
        ).scalar() or 0
        processed_entries = session.execute(
            select(func.count(ProcessingLog.id)).where(ProcessingLog.status == "success")
        ).scalar() or 0
        return {
            "candidates": total_candidates,
            "processed_files": processed_entries,
            "failed_files": failed_entries,
        }
