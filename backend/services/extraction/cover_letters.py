"""Cover letter handling.

A cover letter is not a candidate. It is evidence attached to one, and the fact
it carries that a CV usually does not is the role the person applied for.

Matching a letter to a candidate is done on email first, then on a normalised
name, then on the filename stem. An unmatched letter is stored rather than
discarded so the recruiter can see it arrived.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.logging_config import get_logger
from backend.core.security import neutralise_injection, strip_html
from backend.models.entities import Candidate, SourceDocument
from backend.prompts.cover_letter import COVER_LETTER_JSON_SCHEMA, build_messages
from backend.schemas.jd import CoverLetterExtraction
from backend.services.cv_parser.classify import extract_position_applied
from backend.services.llm.base import LLMError
from backend.services.llm.factory import structured_call
from backend.services.normalization.validators import normalize_phone, validate_email

logger = get_logger(__name__)

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")
# Filename decoration to strip before comparing a letter's name to a candidate's.
_FILENAME_NOISE_RE = re.compile(
    r"(?:cover[\s_-]*letter|coverletter|motivation[\s_-]*letter|letter|cv|resume|"
    r"application|final|draft|copy|v\d+|\d{4}|\(\d+\))",
    re.I,
)
# Everything that marks a file as "the CV" or "the letter" rather than naming a
# person, so the two files of one application reduce to the same key. Bounded on
# both sides: "cl" is stripped from "cl2" but not from "Clark".
_FILE_KEY_NOISE_RE = re.compile(
    r"(?:(?<=^)|(?<=[_\s\-.]))"
    r"(?:cover[\s_-]*letter|coverletter|cvr[\s_-]*ltr|motivation(?:al)?|motivasjon|s[øo]knad|"
    r"brev|anschreiben|bewerbung|application|letter|ltr|cl|cv|resum[eé]|curriculum[\s_-]*vitae|"
    r"profile|final|draft|copy|v\d+|\d{4}|\(\d+\))"
    r"(?=$|[_\s\-.]|\d)",
    re.I,
)


def _name_key(value: Optional[str]) -> str:
    """Order-insensitive name key so "Smith John" matches "John Smith"."""
    if not value:
        return ""
    parts = sorted(
        p for p in "".join(c if c.isalnum() else " " for c in value.lower()).split() if len(p) > 1
    )
    return " ".join(parts)


def read_cover_letter(text: str, filename: str = "") -> Tuple[CoverLetterExtraction, Dict[str, Any]]:
    """Extract the position applied for and a short gist.

    The deterministic extractor runs first. The model is only asked when that
    finds nothing, or to produce the summary, so a letter costs at most one call.
    """
    safe_text, injection_flags = neutralise_injection(text)
    deterministic = extract_position_applied(safe_text)

    meta: Dict[str, Any] = {
        "injection_flags": injection_flags,
        "position_source": "text" if deterministic else None,
        "model": None,
        "duration_ms": 0,
    }

    try:
        result = structured_call(
            build_messages(safe_text[:12000], filename),
            CoverLetterExtraction,
            COVER_LETTER_JSON_SCHEMA,
            schema_name="cover_letter",
            max_tokens=500,
        )
        extraction: CoverLetterExtraction = result.data
        meta["model"] = result.model
        meta["duration_ms"] = result.duration_ms
    except LLMError as exc:
        # The model is optional here: the pattern match already gave us the
        # single most valuable field.
        logger.info("Cover letter read without the model (%s): %s", filename, exc)
        return (
            CoverLetterExtraction(position_applied=deterministic),
            {**meta, "model_error": str(exc)},
        )

    # The phrasing on the page beats the model's reading of it.
    if deterministic:
        extraction.position_applied = deterministic
    elif extraction.position_applied:
        meta["position_source"] = "model"

    return extraction, meta


def paired_candidate(session: Session, letter_hash: str) -> Optional[Candidate]:
    """The candidate whose CV was uploaded together with this letter, if any."""
    from backend.models.entities import LetterPairing, SourceDocument

    pairing = session.execute(
        select(LetterPairing).where(LetterPairing.letter_hash == letter_hash)
    ).scalar_one_or_none()
    if pairing is None:
        return None
    return session.execute(
        select(Candidate)
        .join(SourceDocument, Candidate.source_document_id == SourceDocument.id)
        .where(SourceDocument.file_hash == pairing.cv_hash)
    ).scalars().first()


def match_candidate(
    session: Session, text: str, filename: str, extraction: CoverLetterExtraction,
    file_hash: Optional[str] = None,
) -> Tuple[Optional[Candidate], str]:
    """Find the candidate this letter belongs to.

    Returns ``(candidate, how)`` where ``how`` names the signal that matched. A
    letter uploaded together with a CV goes to that CV's candidate whatever it
    says; everything else is guessed from the letter and its filename.
    """
    if file_hash:
        paired = paired_candidate(session, file_hash)
        if paired is not None:
            return paired, "uploaded with the CV"

    head = text[:2500]

    # 1. Email is unambiguous.
    for raw in _EMAIL_RE.findall(head):
        email = validate_email(raw)
        if not email:
            continue
        found = session.execute(
            select(Candidate).where(Candidate.email == email)
        ).scalar_one_or_none()
        if found is not None:
            return found, "email"

    # 2. Phone, normalised the same way the candidate's was.
    for raw in _PHONE_RE.findall(head):
        phone = normalize_phone(raw)
        if not phone:
            continue
        found = session.execute(
            select(Candidate).where(Candidate.phone_normalized == phone)
        ).scalar_one_or_none()
        if found is not None:
            return found, "phone"

    candidates = list(
        session.execute(select(Candidate).where(Candidate.name.isnot(None))).scalars().all()
    )
    if not candidates:
        return None, "none"

    # 3. A name on the letter, usually the first non-empty line or the sign-off.
    letter_names = _candidate_names_in(text)
    for name in letter_names:
        key = _name_key(name)
        if len(key) < 5:
            continue
        for candidate in candidates:
            if _name_key(candidate.name) == key:
                return candidate, "name"

    # 4. The filename, with cover-letter decoration removed.
    stem = _FILENAME_NOISE_RE.sub(" ", Path(filename).stem)
    stem_key = _name_key(stem)
    if len(stem_key) >= 5:
        for candidate in candidates:
            if _name_key(candidate.name) == stem_key:
                return candidate, "filename"

        best: Optional[Candidate] = None
        best_score = 0.0
        for candidate in candidates:
            score = fuzz.token_sort_ratio(stem_key, _name_key(candidate.name))
            if score > best_score:
                best, best_score = candidate, score
        # Deliberately strict: attaching a letter to the wrong person would put
        # a false "applied for" on their profile.
        if best is not None and best_score >= 90:
            return best, "filename-fuzzy"

    # 5. The CV file's own name. "cl2.pdf" belongs to "cv2.pdf", and
    # "John_CoverLetter_PLM.pdf" to "John_Resume_PLM.pdf", whatever is inside.
    rows = _cv_documents(session)
    letter_key = _file_key(filename)
    if letter_key:
        twins = [c for c, document in rows if _file_key(document.filename) == letter_key]
        if len(twins) == 1:
            return twins[0], "the CV file's name"

    # 6. Wording the letter shares with one stored CV and no other.
    by_content = match_on_content(session, text, rows)
    if by_content is not None:
        return by_content, "wording shared with the CV"

    return None, "none"


def _file_key(filename: Optional[str]) -> str:
    """A filename reduced to what identifies the person, order-insensitive.

    "John_CoverLetter_Acme.pdf" and "John_Resume_Acme.pdf" reduce to
    the same key, and so do "cl2.pdf" and "cv2.pdf".
    """
    stem = _FILE_KEY_NOISE_RE.sub(" ", Path(filename or "").stem)
    parts = sorted(
        p for p in "".join(c if c.isalnum() else " " for c in stem.lower()).split() if p
    )
    return " ".join(parts)


def _cv_documents(session: Session) -> List[Tuple[Candidate, SourceDocument]]:
    """Every candidate with the CV document they were read from."""
    rows = session.execute(
        select(Candidate, SourceDocument)
        .join(SourceDocument, Candidate.source_document_id == SourceDocument.id)
    ).all()
    return [(candidate, document) for candidate, document in rows]


# Words too common in CVs and letters to identify anybody.
_COMMON_WORDS = frozenset(
    """dear hiring manager sincerely regards yours faithfully application applying position role
    company team work working experience experience skills education university college school
    bachelor master degree study studies student year years month months january february march
    april may june july august september october november december present current from until
    responsibilities responsible project projects management managed developed worked with this
    that have has been would will they their there here about which when where what while your
    yours mine also more most very much such than then them these those into over under after
    before during other another please thank thanks best kind regard email phone mobile address
    street city country norway norwegian oslo english language languages reference references
    curriculum vitae resume letter cover motivation interest opportunity opportunities candidate
    people good great strong excellent ability able further forward looking hear soon contact
    attached find enclosed herewith regarding respect sincere consider consideration time""".split()
)
# Words and long digit runs distinctive enough to tie two documents together.
_SIGNATURE_RE = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’\-]{3,}|\d{5,}")


def _signature(text: Optional[str], limit: int = 20000) -> set:
    """The distinctive words in a document: names, employers, places, numbers."""
    if not text:
        return set()
    return {
        token.lower()
        for token in _SIGNATURE_RE.findall(text[:limit])
        if token.lower() not in _COMMON_WORDS
    }


def _proper_nouns(text: Optional[str], limit: int = 20000) -> set:
    """Capitalised words: names, employers, towns, schools, products."""
    if not text:
        return set()
    return {
        token.lower()
        for token in _SIGNATURE_RE.findall(text[:limit])
        if token[:1].isupper() and token.lower() not in _COMMON_WORDS
    }


# How much shared wording it takes. Deliberately hard to reach: a letter on the
# wrong profile puts a false "applied for" on a real person, while one left
# unattached is visible on the Processing panel and can be paired by hand.
_CONTENT_MIN_SCORE = 2.0
_CONTENT_MIN_UNIQUE = 2
_CONTENT_MIN_NAMES = 2
_CONTENT_MARGIN = 2.0


def match_on_content(
    session: Session, text: str, rows: Optional[List[Tuple[Candidate, SourceDocument]]] = None
) -> Optional[Candidate]:
    """The candidate whose CV shares distinctive wording with this letter.

    The last resort, for a letter that names nobody the database knows and whose
    filename says nothing. Words the letter shares with each stored CV are
    weighed by how few CVs contain them, so a shared employer, town or spelling
    of a name counts while "experience" counts for nothing, and one CV has to win
    by a distance.

    Nothing is decided from a single CV: with only one to compare against, every
    shared word looks unique to it, and two documents from the same profession
    share plenty. Rarity only means something once there are several CVs.
    """
    from collections import Counter

    rows = _cv_documents(session) if rows is None else rows
    if len(rows) < 2:
        return None

    letter_tokens = _signature(text)
    if len(letter_tokens) < 5:
        return None
    letter_names = _proper_nouns(text)

    shared: Dict[int, set] = {}
    seen_in: Counter = Counter()
    for candidate, document in rows:
        overlap = letter_tokens & _signature(document.text_content)
        if overlap:
            shared[candidate.id] = overlap
            seen_in.update(overlap)

    if not shared:
        return None

    total = len(rows)
    scores: Dict[int, float] = {}
    unique_words: Dict[int, set] = {}
    for candidate_id, overlap in shared.items():
        # A word every CV contains says nothing about which CV this is.
        usable = [t for t in overlap if seen_in[t] < total]
        scores[candidate_id] = sum(1.0 / seen_in[t] for t in usable)
        unique_words[candidate_id] = {t for t in usable if seen_in[t] == 1}

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_id, best_score = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
    unique = unique_words[best_id]

    if best_score < _CONTENT_MIN_SCORE or len(unique) < _CONTENT_MIN_UNIQUE:
        return None
    # At least a couple of the words only this CV has must be names rather than
    # ordinary vocabulary: a person, an employer, a town, a school.
    if len(unique & letter_names) < _CONTENT_MIN_NAMES:
        return None
    if runner_up and best_score < runner_up * _CONTENT_MARGIN:
        return None
    return next(candidate for candidate, _ in rows if candidate.id == best_id)


def _candidate_names_in(text: str) -> List[str]:
    """Name-shaped lines from the top and bottom of a letter."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []

    def looks_like_a_name(line: str) -> bool:
        if len(line) > 60 or "@" in line:
            return False
        words = line.split()
        if not 2 <= len(words) <= 4:
            return False
        return all(w[:1].isupper() and w.replace("-", "").replace("'", "").isalpha() for w in words)

    return [ln for ln in lines[:4] + lines[-4:] if looks_like_a_name(ln)]


def attach_to_candidate(
    session: Session,
    candidate: Candidate,
    document: SourceDocument,
    extraction: CoverLetterExtraction,
    meta: Dict[str, Any],
) -> None:
    """Record the letter's findings on the candidate."""
    candidate.cover_letter_document_id = document.id
    if extraction.company_applied_to:
        candidate.company_applied_to = strip_html(extraction.company_applied_to)[:240]
    if extraction.position_applied:
        candidate.position_applied = strip_html(extraction.position_applied)[:240]
        candidate.position_applied_source = meta.get("position_source") or "cover_letter"
    if extraction.summary:
        candidate.cover_letter_summary = strip_html(extraction.summary)[:1200]
    session.flush()


def attach_pending_letters(session: Session) -> List[Dict[str, Any]]:
    """Attach stored cover letters whose candidate only arrived later.

    A folder is read in name order, so "Cover Letter.pdf" is read before
    "CV.pdf" and has nobody to attach to yet. This re-matches every unattached
    letter against the candidates now in the database. Nothing is re-read and no
    model is called: what the letter said was kept when it was first read.
    """
    attached: List[Dict[str, Any]] = []
    for pending in unattached_letters(session):
        document = session.get(SourceDocument, pending["id"])
        if document is None or not document.text_content:
            continue

        paired = paired_candidate(session, document.file_hash)
        saved = dict(document.letter_extraction or {})
        position_source = saved.pop("position_source", None)
        if saved:
            extraction = CoverLetterExtraction.model_validate(saved)
        else:  # stored by a version that kept nothing: read the role from the text
            extraction = CoverLetterExtraction(
                position_applied=extract_position_applied(document.text_content)
            )
            position_source = "text"

        if paired is not None:
            candidate, how = paired, "uploaded with the CV"
        else:
            candidate, how = match_candidate(
                session, document.text_content, document.filename, extraction, document.file_hash
            )
        if candidate is None:
            continue
        attach_to_candidate(session, candidate, document, extraction, {"position_source": position_source})
        logger.info(
            "Cover letter %s attached to %s on %s after its CV was read",
            document.filename, candidate.candidate_code, how,
        )
        attached.append(
            {"filename": document.filename, "candidate_code": candidate.candidate_code, "matched_on": how}
        )
    return attached


def unattached_letters(session: Session) -> List[Dict[str, Any]]:
    """Cover letters in the database that no candidate claims."""
    attached = {
        row[0]
        for row in session.execute(
            select(Candidate.cover_letter_document_id).where(
                Candidate.cover_letter_document_id.isnot(None)
            )
        )
    }
    documents = session.execute(
        select(SourceDocument).where(SourceDocument.document_type == "cover_letter")
    ).scalars().all()

    return [
        {
            "id": d.id,
            "filename": d.filename,
            "path": d.original_path,
            "characters": d.char_count,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in documents
        if d.id not in attached
    ]
