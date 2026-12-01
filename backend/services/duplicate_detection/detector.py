"""Duplicate candidate detection (requirement 36).

Four independent signals, strongest first:

1. File hash        identical bytes
2. Text fingerprint identical extracted text (same CV exported twice)
3. Contact match    same email, or same normalised phone plus a similar name
4. Content match    fuzzy similarity of name, employers and CV text

Nothing is ever deleted automatically. Every pair is written to
``duplicate_pairs`` with its reasons for the recruiter to confirm or dismiss.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.models.entities import AuditLog, Candidate, DuplicatePair, SourceDocument

logger = get_logger(__name__)

# A pair must reach this score to be reported at all.
MIN_REPORTABLE = 70.0


def _name_key(name: Optional[str]) -> str:
    """Order-insensitive name key, so "Smith John" matches "John Smith"."""
    if not name:
        return ""
    parts = sorted(p for p in "".join(c if c.isalnum() else " " for c in name.lower()).split() if len(p) > 1)
    return " ".join(parts)


def _blocking_keys(candidate: Candidate, document: Optional[SourceDocument]) -> List[str]:
    """Cheap keys used to avoid comparing every candidate with every other.

    Without blocking this is O(n^2); on 5,000 CVs that is 12.5 million
    comparisons. Blocking reduces it to pairs that share a plausible signal.
    """
    keys: List[str] = []
    if candidate.email:
        keys.append(f"email:{candidate.email}")
    if candidate.phone_normalized:
        keys.append(f"phone:{candidate.phone_normalized}")

    name_key = _name_key(candidate.name)
    if name_key:
        keys.append(f"name:{name_key}")
        # Surname alone catches "J. Smith" against "John Smith".
        tokens = name_key.split()
        if tokens:
            keys.append(f"nametoken:{tokens[-1]}")

    if document:
        if document.file_hash:
            keys.append(f"hash:{document.file_hash}")
        if document.text_fingerprint:
            keys.append(f"text:{document.text_fingerprint}")
    return keys


def _compare(
    a: Candidate,
    b: Candidate,
    doc_a: Optional[SourceDocument],
    doc_b: Optional[SourceDocument],
) -> Tuple[float, str, List[str]]:
    """Score one pair. Returns ``(similarity, match_type, reasons)``."""
    reasons: List[str] = []

    if doc_a and doc_b and doc_a.file_hash and doc_a.file_hash == doc_b.file_hash:
        return 100.0, "file_hash", ["The two files are byte-for-byte identical."]

    if doc_a and doc_b and doc_a.text_fingerprint and doc_a.text_fingerprint == doc_b.text_fingerprint:
        return 99.0, "text_fingerprint", ["The extracted text of both CVs is identical."]

    name_similarity = 0.0
    key_a, key_b = _name_key(a.name), _name_key(b.name)
    if key_a and key_b:
        name_similarity = fuzz.token_sort_ratio(key_a, key_b)

    if a.email and b.email and a.email == b.email:
        reasons.append(f"Both CVs carry the same email address ({a.email}).")
        score = 96.0 if name_similarity >= 70 else 88.0
        if name_similarity < 70 and a.name and b.name:
            reasons.append(f"The names differ: '{a.name}' and '{b.name}'.")
        return score, "email", reasons

    if a.phone_normalized and b.phone_normalized and a.phone_normalized == b.phone_normalized:
        reasons.append("Both CVs carry the same phone number.")
        if name_similarity >= 80:
            reasons.append(f"The names are {name_similarity:.0f}% similar.")
            return 94.0, "phone", reasons
        return 80.0, "phone", reasons

    # Content comparison: name plus employers plus overall text.
    if name_similarity < 75:
        return 0.0, "none", []

    reasons.append(f"The names are {name_similarity:.0f}% similar.")

    companies_a = {e.company.lower() for e in a.employment if e.company}
    companies_b = {e.company.lower() for e in b.employment if e.company}
    company_overlap = 0.0
    if companies_a and companies_b:
        shared = companies_a & companies_b
        company_overlap = (len(shared) / min(len(companies_a), len(companies_b))) * 100.0
        if shared:
            reasons.append(f"Shared employer(s): {', '.join(sorted(shared))}.")

    text_similarity = 0.0
    if doc_a and doc_b and doc_a.text_content and doc_b.text_content:
        # Compare a bounded prefix; full-document ratio on long CVs is costly
        # and adds little over the first few thousand characters.
        text_similarity = fuzz.ratio(
            " ".join(doc_a.text_content.lower().split())[:4000],
            " ".join(doc_b.text_content.lower().split())[:4000],
        )
        reasons.append(f"The CV text is {text_similarity:.0f}% similar.")

    similarity = (name_similarity * 0.35) + (company_overlap * 0.25) + (text_similarity * 0.40)
    return similarity, "content", reasons


def detect_duplicates(session: Session, threshold: Optional[int] = None) -> Dict[str, Any]:
    """Scan every candidate and record likely duplicate pairs."""
    threshold = threshold if threshold is not None else get_settings().processing.duplicate_similarity_threshold
    cutoff = max(MIN_REPORTABLE, float(threshold))

    candidates = list(
        session.execute(
            select(Candidate).options(
                selectinload(Candidate.employment), selectinload(Candidate.source_document)
            )
        ).scalars().all()
    )
    documents = {c.id: c.source_document for c in candidates}

    buckets: Dict[str, List[Candidate]] = defaultdict(list)
    for candidate in candidates:
        for key in _blocking_keys(candidate, documents.get(candidate.id)):
            buckets[key].append(candidate)

    compared: set[Tuple[int, int]] = set()
    found: List[Dict[str, Any]] = []
    comparisons = 0

    for bucket in buckets.values():
        if len(bucket) < 2:
            continue
        for index, first in enumerate(bucket):
            for second in bucket[index + 1 :]:
                pair = (min(first.id, second.id), max(first.id, second.id))
                if pair in compared:
                    continue
                compared.add(pair)
                comparisons += 1

                similarity, match_type, reasons = _compare(
                    first, second, documents.get(first.id), documents.get(second.id)
                )
                if similarity < cutoff:
                    continue

                found.append(
                    {
                        "candidate_a_id": pair[0],
                        "candidate_b_id": pair[1],
                        "similarity": round(similarity, 1),
                        "match_type": match_type,
                        "reasons": reasons,
                    }
                )

    stored = 0
    for entry in found:
        existing = session.execute(
            select(DuplicatePair).where(
                DuplicatePair.candidate_a_id == entry["candidate_a_id"],
                DuplicatePair.candidate_b_id == entry["candidate_b_id"],
            )
        ).scalar_one_or_none()

        if existing is None:
            session.add(DuplicatePair(**entry, status="pending"))
            stored += 1
        elif existing.status == "pending":
            existing.similarity = entry["similarity"]
            existing.match_type = entry["match_type"]
            existing.reasons = entry["reasons"]

    session.add(
        AuditLog(
            entity_type="duplicates",
            entity_id=None,
            action="scan",
            detail={
                "candidates": len(candidates),
                "comparisons": comparisons,
                "pairs_found": len(found),
                "pairs_new": stored,
                "threshold": cutoff,
            },
        )
    )
    session.flush()

    logger.info(
        "Duplicate scan: %d candidates, %d comparisons (of %d possible), %d pair(s) above %.0f%%",
        len(candidates), comparisons, len(candidates) * (len(candidates) - 1) // 2, len(found), cutoff,
    )
    return {
        "candidates_scanned": len(candidates),
        "comparisons": comparisons,
        "pairs_found": len(found),
        "pairs_new": stored,
        "threshold": cutoff,
    }


def list_duplicates(session: Session, status: Optional[str] = None) -> List[Dict[str, Any]]:
    """Duplicate pairs with both candidates resolved for display."""
    statement = select(DuplicatePair).order_by(DuplicatePair.similarity.desc())
    if status:
        statement = statement.where(DuplicatePair.status == status)

    pairs = list(session.execute(statement).scalars().all())
    ids = {p.candidate_a_id for p in pairs} | {p.candidate_b_id for p in pairs}
    if not ids:
        return []

    lookup = {
        c.id: c
        for c in session.execute(
            select(Candidate)
            .options(selectinload(Candidate.source_document))
            .where(Candidate.id.in_(ids))
        ).scalars()
    }

    def brief(candidate_id: int) -> Optional[Dict[str, Any]]:
        candidate = lookup.get(candidate_id)
        if candidate is None:
            return None
        return {
            "id": candidate.id,
            "candidate_code": candidate.candidate_code,
            "name": candidate.name,
            "email": candidate.email,
            "phone": candidate.phone,
            "current_job_title": candidate.current_job_title,
            "current_company": candidate.current_company,
            "total_experience_years": candidate.total_experience_years,
            "cv_filename": candidate.source_document.filename if candidate.source_document else None,
            "created_at": candidate.created_at.isoformat() if candidate.created_at else None,
        }

    results: List[Dict[str, Any]] = []
    for pair in pairs:
        a, b = brief(pair.candidate_a_id), brief(pair.candidate_b_id)
        if a is None or b is None:
            continue
        results.append(
            {
                "id": pair.id,
                "similarity": round(pair.similarity, 1),
                "match_type": pair.match_type,
                "reasons": pair.reasons or [],
                "status": pair.status,
                "candidate_a": a,
                "candidate_b": b,
                "reviewed_at": pair.reviewed_at.isoformat() if pair.reviewed_at else None,
            }
        )
    return results


def review_duplicate(session: Session, pair_id: int, decision: str) -> Dict[str, Any]:
    """Record the recruiter's verdict on a pair.

    ``decision`` is confirmed, dismissed, or merged. Nothing is deleted here;
    removing a candidate is a separate explicit action.
    """
    if decision not in {"confirmed", "dismissed", "merged"}:
        raise ValueError("Decision must be 'confirmed', 'dismissed' or 'merged'.")

    pair = session.get(DuplicatePair, pair_id)
    if pair is None:
        raise ValueError(f"Duplicate pair {pair_id} does not exist.")

    pair.status = decision
    pair.reviewed_at = datetime.now(timezone.utc)
    session.add(
        AuditLog(
            entity_type="duplicate_pair",
            entity_id=pair_id,
            action=f"reviewed:{decision}",
            detail={
                "candidate_a_id": pair.candidate_a_id,
                "candidate_b_id": pair.candidate_b_id,
                "similarity": pair.similarity,
            },
        )
    )
    session.flush()
    return {"id": pair_id, "status": decision}


def duplicate_summary(session: Session) -> Dict[str, int]:
    from sqlalchemy import func

    rows = session.execute(
        select(DuplicatePair.status, func.count(DuplicatePair.id)).group_by(DuplicatePair.status)
    ).all()
    summary = {status: count for status, count in rows}
    summary["total"] = sum(summary.values())
    summary.setdefault("pending", 0)
    return summary
