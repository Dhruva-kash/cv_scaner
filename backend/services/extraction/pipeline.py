"""CV extraction pipeline: the stages, in order.

    file -> parse -> injection defence -> LLM -> validate -> normalise -> persist

This module is the orchestration alone. Each stage lives in its own module
beside it, and the comment on each import below says what that stage does:

    outcomes.py           what a reading ends as - the error and the outcome
    documents.py          stage 1: parse the file, defang its text
    llm_extraction.py     stage 2: ask the model, validate the reply
    source_text.py        helpers for reading the CV's own words and dates
    employment_rows.py    stage 3a: roles
    education_rows.py     stage 3b: qualifications
    skill_rows.py         stage 3c: skills
    profile_fields.py     stage 3d: contact, name, current role, claimed years
    evidence.py           each stored fact traced back to its line of the CV
    persistence.py        stage 4: write the candidate, and the repair passes
    summaries.py          stage 5: the optional AI summary

Every number the recruiter sees is computed in Python. The LLM's own
``total_experience_years`` is kept as a *claim* for the data-quality check and
never used as the authoritative figure.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.models.entities import Candidate, DataQualityFlag, RemovedFile, SourceDocument
from backend.services.cv_parser.base import ParseResult
from backend.services.cv_parser.classify import classify_document
from backend.services.cv_parser.dispatcher import file_hash, text_fingerprint
from backend.services.extraction.documents import load_document
from backend.services.extraction.llm_extraction import extract_structured
from backend.services.extraction.outcomes import ExtractionError, ExtractionOutcome
from backend.services.extraction.persistence import persist_candidate
from backend.services.extraction.summaries import generate_summary_from_extraction, verify_summary

logger = get_logger(__name__)


def _process_cover_letter(
    session: Session,
    path: Path,
    parsed: ParseResult,
    digest: str,
    classification,
    started: float,
) -> ExtractionOutcome:
    """Store a cover letter and attach it to the candidate it belongs to."""
    from backend.services.extraction.cover_letters import (
        attach_to_candidate,
        match_candidate,
        read_cover_letter,
    )

    extraction, meta = read_cover_letter(parsed.text, path.name)
    document = register_document(session, path, parsed, digest, document_type="cover_letter")
    document.letter_extraction = {
        **extraction.model_dump(mode="json"),
        "position_source": meta.get("position_source"),
    }

    candidate, how = match_candidate(session, parsed.text, path.name, extraction, digest)

    outcome = ExtractionOutcome(
        status="cover_letter",
        stage="cover_letter",
        model=meta.get("model"),
        duration_ms=int((time.perf_counter() - started) * 1000),
    )

    if candidate is None:
        outcome.warnings.append(
            "This is a cover letter, but no candidate in the database matches it yet. "
            "It is attached by itself once that person's CV has been read."
        )
        logger.info("Cover letter %s did not match any candidate.", path.name)
        return outcome

    attach_to_candidate(session, candidate, document, extraction, meta)
    outcome.candidate_id = candidate.id
    outcome.candidate_code = candidate.candidate_code
    outcome.warnings.append(
        f"Cover letter attached to {candidate.candidate_code} (matched on {how})."
        + (f" Applying for: {extraction.position_applied}." if extraction.position_applied else "")
    )
    logger.info(
        "Cover letter %s attached to %s on %s (position: %s)",
        path.name, candidate.candidate_code, how, extraction.position_applied or "not stated",
    )
    return outcome


def register_document(
    session: Session,
    path: Path,
    parsed: ParseResult,
    digest: str,
    document_type: str = "cv",
) -> SourceDocument:
    """Create or update the source_documents row for this file."""
    document = session.execute(
        select(SourceDocument).where(SourceDocument.file_hash == digest)
    ).scalar_one_or_none()

    if document is None:
        document = SourceDocument(file_hash=digest, filename=path.name, original_path=str(path))
        session.add(document)

    document.filename = path.name
    document.original_path = str(path)
    document.file_size_bytes = path.stat().st_size
    document.file_type = path.suffix.lower().lstrip(".")
    document.page_count = parsed.page_count
    document.char_count = parsed.char_count
    document.extraction_method = parsed.method
    document.is_scanned = parsed.is_scanned
    document.parse_warnings = parsed.warnings
    document.text_content = parsed.text
    document.text_fingerprint = text_fingerprint(parsed.text)
    document.document_type = document_type
    session.flush()
    return document


def process_cv_file(
    session: Session,
    path: Path,
    *,
    force_reprocess: bool = False,
    generate_ai_summary: Optional[bool] = None,
) -> ExtractionOutcome:
    """Run the full pipeline for one file.

    Raises ``ExtractionError`` for a failure that belongs to this file alone; the
    batch runner catches it and moves on.
    """
    settings = get_settings()
    started = time.perf_counter()
    outcome = ExtractionOutcome()

    try:
        digest = file_hash(path)
    except OSError as exc:
        raise ExtractionError(f"File could not be read: {exc}", stage="read") from exc

    # A recruiter removed this CV; a folder run must not bring it back.
    removed = session.execute(
        select(RemovedFile).where(RemovedFile.file_hash == digest)
    ).scalar_one_or_none()
    if removed is not None:
        outcome.status = "skipped"
        outcome.stage = "removed"
        outcome.warnings.append(
            f"This CV was removed on {removed.removed_at:%d %b %Y}, so it was not read again. "
            "Upload it again to add it back."
        )
        outcome.duration_ms = int((time.perf_counter() - started) * 1000)
        return outcome

    existing_document = session.execute(
        select(SourceDocument).where(SourceDocument.file_hash == digest)
    ).scalar_one_or_none()

    existing_candidate: Optional[Candidate] = None
    if existing_document is not None:
        existing_candidate = session.execute(
            select(Candidate).where(Candidate.source_document_id == existing_document.id)
        ).scalar_one_or_none()
        # A cover letter already attached counts as known too: without this every
        # folder run read each letter with the model again, minutes apiece on a CPU.
        known = existing_candidate or session.execute(
            select(Candidate).where(Candidate.cover_letter_document_id == existing_document.id)
        ).scalars().first()
        if known is not None and not force_reprocess:
            # Identical bytes already extracted: skip the LLM call entirely.
            outcome.candidate_id = known.id
            outcome.candidate_code = known.candidate_code
            outcome.status = "skipped"
            outcome.stage = "duplicate"
            outcome.was_duplicate_of = known.candidate_code
            outcome.duration_ms = int((time.perf_counter() - started) * 1000)
            return outcome

    # Parsing and inference happen before any write. An LLM call can take
    # minutes on CPU-only hardware, and holding SQLite's write lock for that
    # long would block every other worker in the batch.
    parsed, safe_text, injection_flags = load_document(path)

    # A cover letter is evidence about a candidate, not a candidate. It takes a
    # different, much cheaper path.
    classification = classify_document(path.name, parsed.text)
    if classification.is_cover_letter:
        return _process_cover_letter(
            session, path, parsed, digest, classification, started
        )

    extraction, meta = extract_structured(safe_text, path.name)

    should_summarise = (
        settings.processing.generate_summary if generate_ai_summary is None else generate_ai_summary
    )
    summary_text: Optional[str] = None
    unsupported_summary: List[str] = []
    if should_summarise:
        summary_text = generate_summary_from_extraction(extraction, parsed.text)
        summary_text, unsupported_summary = verify_summary(summary_text, parsed.text)
        if unsupported_summary:
            logger.warning(
                "%s: discarded the generated summary because it named %d skill(s) absent from the CV.",
                path.name, len(unsupported_summary),
            )

    # Everything below is a short write transaction.
    document = register_document(session, path, parsed, digest)

    # Re-check inside the write transaction. Two workers can start on identical
    # files before either has committed, and without this both would create a
    # candidate for the same document.
    if existing_candidate is None:
        existing_candidate = session.execute(
            select(Candidate).where(Candidate.source_document_id == document.id)
        ).scalar_one_or_none()

    candidate, warnings = persist_candidate(
        session,
        document=document,
        extraction=extraction,
        meta=meta,
        injection_flags=injection_flags,
        existing=existing_candidate,
    )
    if summary_text:
        candidate.ai_summary = summary_text
    if unsupported_summary:
        session.add(
            DataQualityFlag(
                candidate_id=candidate.id,
                code="summary_discarded",
                severity="warning",
                message=(
                    "The generated summary was discarded because it named "
                    f"{len(unsupported_summary)} skill(s) that do not appear on the CV: "
                    f"{', '.join(unsupported_summary[:8])}. "
                    "The extracted facts below are unaffected. A larger local model produces "
                    "more reliable summaries."
                ),
                field="ai_summary",
            )
        )

    session.flush()

    outcome.candidate_id = candidate.id
    outcome.candidate_code = candidate.candidate_code
    outcome.status = "success"
    outcome.stage = "complete"
    outcome.model = meta.get("model")
    outcome.attempts = int(meta.get("attempts", 1))
    outcome.duration_ms = int((time.perf_counter() - started) * 1000)
    outcome.warnings = warnings + list(parsed.warnings)
    return outcome
