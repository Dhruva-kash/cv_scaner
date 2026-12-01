"""One-off maintenance for databases created before a schema change.

Safe to run repeatedly: every step is idempotent and none of them call the model.

    python scripts/backfill.py
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from backend.database.session import init_db, session_scope  # noqa: E402
from backend.models.entities import Candidate, SourceDocument  # noqa: E402
from backend.prompts.candidate_summary import (  # noqa: E402
    SUMMARY_MAX_WORDS,
    enforce_summary_length,
)
from backend.services.cv_parser.classify import classify_document  # noqa: E402


def backfill_document_types() -> int:
    """Classify documents stored before the cv/cover_letter split existed."""
    changed = 0
    with session_scope() as session:
        documents = session.query(SourceDocument).filter(
            SourceDocument.document_type.is_(None)
        ).all()
        for document in documents:
            result = classify_document(document.filename or "", document.text_content or "")
            document.document_type = result.document_type
            changed += 1
    return changed


def trim_long_summaries() -> int:
    """Bring summaries written before the word budget back inside it.

    Trimming happens at a sentence boundary and needs no model call, so this is
    fast and produces the same result every time.
    """
    changed = 0
    with session_scope() as session:
        candidates = session.query(Candidate).filter(Candidate.ai_summary.isnot(None)).all()
        for candidate in candidates:
            original = candidate.ai_summary or ""
            if len(original.split()) <= SUMMARY_MAX_WORDS:
                continue
            trimmed = enforce_summary_length(original)
            if trimmed != original:
                candidate.ai_summary = trimmed
                changed += 1
    return changed


def main() -> None:
    init_db()

    typed = backfill_document_types()
    print(f"Document types set on {typed} document(s).")

    trimmed = trim_long_summaries()
    print(f"Summaries trimmed to {SUMMARY_MAX_WORDS} words on {trimmed} candidate(s).")

    with session_scope() as session:
        rows = session.query(Candidate).filter(Candidate.ai_summary.isnot(None)).all()
        if rows:
            lengths = [len(c.ai_summary.split()) for c in rows]
            over = sum(1 for n in lengths if n > SUMMARY_MAX_WORDS)
            print(
                f"Summary length now: min {min(lengths)}, max {max(lengths)}, "
                f"average {sum(lengths) / len(lengths):.0f} words, {over} still over budget."
            )


if __name__ == "__main__":
    main()
