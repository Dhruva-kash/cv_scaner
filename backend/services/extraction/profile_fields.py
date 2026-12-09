"""Stage 3d: the fields that describe the candidate rather than a row.

Contact details, the name as the candidate writes it, which role is current,
the years of experience they claim, and the facts no line of the CV supports.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from rapidfuzz import fuzz

from backend.schemas.cv import CVExtraction
from backend.services.normalization.validators import normalize_phone, validate_email


def _facts_not_in_text(
    employment_rows: List[Dict[str, Any]],
    education_rows: List[Dict[str, Any]],
    source_text: Optional[str],
) -> List[str]:
    """Employers, job titles and institutions that appear nowhere in the CV.

    Skills have been checked against the document for a while; these three
    carry as much weight on a profile and are just as easy for a small model to
    invent or to blend together ("Northgate Analytics" out of two employers).
    Nothing is thrown away here - a role is too valuable to drop on a spelling -
    but the recruiter is told which facts the document does not support.
    """
    if not source_text:
        return []

    folded = _fold(source_text)
    missing: List[str] = []
    seen: set = set()

    def check(value: Optional[str], label: str) -> None:
        if not value or len(value.strip()) < 3:
            return
        key = value.strip().lower()
        if key in seen:
            return
        seen.add(key)
        target = _fold(value)
        if target in folded:
            return
        # Tolerant of a missing accent or a dropped letter, strict about a name
        # the document simply does not carry.
        if fuzz.partial_ratio(target, folded) >= 90:
            return
        missing.append(f"{label}: {value.strip()}")

    for row in employment_rows:
        check(row.get("company"), "employer")
        check(row.get("job_title"), "job title")
    for row in education_rows:
        check(row.get("institution"), "institution")
    return missing


_TEXT_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_TEXT_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")


def _contact_from_text(source_text: Optional[str]) -> Tuple[List[str], List[str]]:
    """The e-mail addresses and phone numbers the document itself carries."""
    if not source_text:
        return [], []
    head = source_text[:4000]
    emails = [e for e in (validate_email(m) for m in _TEXT_EMAIL_RE.findall(head)) if e]
    phones = [p for p in (normalize_phone(m) for m in _TEXT_PHONE_RE.findall(head)) if p]
    return emails, phones


def _settle_contact(
    model_value: Optional[str], found: List[str], normalise=lambda v: v
) -> Tuple[Optional[str], Optional[str]]:
    """Reconcile a contact detail with what the document says.

    Returns ``(value, correction)``. The document wins: a model that drops a
    letter from an address gives a recruiter a bounced e-mail, and the address
    is sitting right there in the text. The model's value is kept only when the
    document offers nothing to check it against.
    """
    cleaned = normalise(model_value) if model_value else None
    if not found:
        return cleaned, None
    if cleaned and cleaned.lower() in {f.lower() for f in found}:
        return cleaned, None
    if not cleaned:
        return found[0], None
    # Close to one in the document: the model mistyped it.
    best = max(found, key=lambda f: fuzz.ratio(f.lower(), cleaned.lower()))
    if fuzz.ratio(best.lower(), cleaned.lower()) >= 70:
        return best, f"{cleaned} -> {best}"
    return found[0], f"{cleaned} -> {found[0]}"


_NAME_TOKEN_RE = re.compile(r"[^\W\d_]+(?:['’.\-][^\W\d_]+)*\.?")


def _fold(text: str) -> str:
    """Lower case without accents, so "Maria" is closest to "María", not to "Mario"."""
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _name_as_written(name: Optional[str], source_text: Optional[str]) -> Optional[str]:
    """The candidate's name spelled as the CV spells it.

    Models occasionally drop or swap a letter ("Alekandra" for "ALEKSANDRA"),
    and a misspelt name breaks search, duplicate detection and the shortlist.
    A name found verbatim in the CV is kept. Otherwise the opening lines, where
    a CV names its owner, are searched for a sequence of the same number of
    words that differs by no more than a typo, and the CV's spelling is used.
    """
    if not name or not source_text:
        return name
    if " ".join(name.lower().split()) in " ".join(source_text.lower().split()):
        return name
    from rapidfuzz import fuzz

    size = len(name.split())
    best_score, best = 0.0, None
    for line in source_text.splitlines()[:15]:
        tokens = _NAME_TOKEN_RE.findall(line)
        for start in range(len(tokens) - size + 1):
            candidate = " ".join(tokens[start:start + size])
            score = fuzz.ratio(_fold(candidate), _fold(name))
            if score > best_score:
                best_score, best = score, candidate
    return best if best and best_score >= 85 else name


def _display_name(name: Optional[str]) -> Optional[str]:
    """ "EMMA LINDQVIST" as "Emma Lindqvist", so capitalised headings list like other names.

    Only a name written entirely in capitals changes; "KIM Min-jun" or "McDonald"
    keep the writer's own capitalisation.
    """
    if not name or not name.isupper():
        return name
    words = re.sub(r"[^\W\d_]+", lambda m: m.group(0).capitalize(), name.lower()).split(" ")
    return " ".join(
        word.lower() if index and word.lower() in _NAME_PARTICLES else word for index, word in enumerate(words)
    )


_NAME_PARTICLES = frozenset(
    {"de", "del", "della", "la", "le", "van", "von", "der", "den", "da", "di", "du", "dos", "das"}
)


def _pick_current_role(
    employment_rows: List[Dict[str, Any]], extraction: CVExtraction
) -> Tuple[Optional[str], Optional[str]]:
    """Determine the current title and employer from the dated history.

    The model's own answer is used only when the employment rows are silent.
    """
    current = [r for r in employment_rows if r.get("is_current")]
    if current:
        chosen = current[0]
        return chosen.get("job_title"), chosen.get("company")

    dated = [r for r in employment_rows if r.get("end_date")]
    if dated:
        chosen = max(dated, key=lambda r: str(r.get("end_date")))
        return chosen.get("job_title"), chosen.get("company")

    if employment_rows:
        first = employment_rows[0]
        return first.get("job_title"), first.get("company")

    return extraction.professional.current_job_title, extraction.professional.current_company


_NUMBER_WORDS = {
    1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine",
    10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
    17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty", 25: "twenty-five", 30: "thirty",
}
_YEARS_UNIT = r"\s*(?:\+|plus)?\s*-?\s*(?:years?|yrs?|jahre|jahren|ans|años|anos|anni|jaar|jaren)\b"


def _stated_years(claim: Optional[float], source_text: Optional[str]) -> Optional[float]:
    """The model's experience figure, kept only when the CV states that many years.

    Models return a figure the CV never gives (a CV with no summary came back as
    "2 years" against 9.75 years of dated roles), which raised a false
    mismatch warning and, for a CV without dates, would have become its total.
    """
    if claim is None or not source_text:
        return claim
    if float(claim).is_integer():
        number = int(claim)
        forms = [rf"{number}(?:[.,]0)?"] + ([_NUMBER_WORDS[number]] if number in _NUMBER_WORDS else [])
    else:
        forms = [f"{claim:g}".replace(".", "[.,]")]
    pattern = rf"(?<![\w.,-])(?:{'|'.join(forms)}){_YEARS_UNIT}"
    return claim if re.search(pattern, source_text, re.I) else None


def _relevant_experience(
    experience: Dict[str, Any], claimed: Optional[float], total: Optional[float]
) -> Optional[float]:
    """Years in the candidate's main field, never more than the total.

    Computed from the dates of the roles the model did not mark as outside that
    field. The model's own figure used to be stored as-is and often exceeded the
    computed total; it is now used only when no role has usable dates, capped
    at the total.
    """
    if experience["total_months"]:
        return experience["relevant_years"] or None
    if claimed is not None and total is not None:
        return min(claimed, total)
    return claimed
