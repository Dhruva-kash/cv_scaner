"""Tell a CV apart from a cover letter.

Recruiters routinely drop both into the same folder. A cover letter is a poor
CV (it has no employment table) but it carries something a CV usually does not:
the role the person is actually applying for.

Classification uses the filename first, then the document's own shape. Both
signals are cheap and neither calls a model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

_FILENAME_COVER_RE = re.compile(
    r"(?:^|[_\s\-.])(?:cover[\s_-]*letter|coverletter|cvr[\s_-]*ltr|motivation[\s_-]*letter|"
    r"letter[\s_-]*of[\s_-]*(?:application|interest|motivation)|application[\s_-]*letter)(?:$|[_\s\-.])",
    re.I,
)
_FILENAME_CV_RE = re.compile(
    r"(?:^|[_\s\-.])(?:cv|resume|resum[ée]|curriculum[\s_-]*vitae|profile)(?:$|[_\s\-.0-9])", re.I
)
# Weaker than _FILENAME_COVER_RE and used only for reading order, never to
# classify: short forms ("cl2") and other languages ("søknad", "motivasjon").
_FILENAME_LETTER_HINT_RE = re.compile(
    r"(?:^|[_\s\-.])(?:cl|cover|letter|ltr|motivation|motivasjon|motivational|"
    r"application|s[øo]knad|brev|lettre|anschreiben|bewerbung)(?:$|[_\s\-.]|\d)",
    re.I,
)

# Openings and closings that only a letter has.
_SALUTATION_RE = re.compile(
    r"\b(?:dear\s+(?:sir|madam|hiring|recruit|mr\.?|ms\.?|mrs\.?|dr\.?|team|"
    r"hr\b|human\s+resources|[A-Z][a-z]+)|to\s+whom\s+it\s+may\s+concern)",
    re.I,
)
_CLOSING_RE = re.compile(
    r"\b(?:yours\s+(?:sincerely|faithfully|truly)|kind\s+regards|best\s+regards|"
    r"sincerely(?:\s+yours)?|warm\s+regards|respectfully)\b",
    re.I,
)
_APPLY_INTENT_RE = re.compile(
    r"\b(?:i\s+am\s+writing|i\s+would\s+like\s+to\s+apply|i\s+wish\s+to\s+apply|"
    r"please\s+(?:accept|consider)\s+(?:this|my)|i\s+am\s+(?:excited|delighted|pleased)\s+to\s+apply|"
    r"i\s+am\s+applying)\b",
    re.I,
)

# Section headings that only a CV has.
_CV_SECTION_RE = re.compile(
    r"^\s*(?:work\s+experience|professional\s+experience|experience|work\s+history|employment(?:\s+history)?|"
    r"education(?:\s+and\s+qualifications)?|technical\s+skills|key\s+skills|skills(?:\s*&\s*\w+)?|"
    r"certifications?|qualifications|career\s+(?:history|summary)|professional\s+summary|projects|"
    r"internships?)\s*:?\s*$",
    re.I | re.M,
)

# The phrases that name the role being applied for.
_POSITION_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:re|ref|subject|position|role|vacancy|job\s+title|applying\s+for)\s*[:\-]\s*"
        r"(?:the\s+)?(?:position\s+of\s+|role\s+of\s+)?([^\n\r|]{3,90})",
        re.I,
    ),
    re.compile(
        r"\b(?:apply|applying|application)\s+for\s+(?:the\s+)?(?:position\s+of\s+|role\s+of\s+|"
        r"post\s+of\s+|job\s+of\s+)?(?:the\s+)?([^\n\r.,;|]{3,90})",
        re.I,
    ),
    re.compile(
        r"\bexpress\s+my\s+interest\s+in\s+(?:the\s+)?([^\n\r.,;|]{3,90})", re.I
    ),
    re.compile(
        r"\binterest\s+in\s+the\s+([^\n\r.,;|]{3,90}?)\s+(?:position|role|vacancy|opening)", re.I
    ),
)

# Trailing noise that follows the role name in a sentence.
_POSITION_TRIM_RE = re.compile(
    r"\s+(?:at|with|for|in|advertised|as\s+advertised|position|role|vacancy|opening|"
    r"posted|listed|which|that|and\s+i|because)\b.*$",
    re.I,
)
_POSITION_NOISE_RE = re.compile(r"^(?:a|an|the|your|this)\s+", re.I)
# A job title never opens with a pronoun or an auxiliary verb. Without this,
# "Position: I have been working in data engineering" yields "I have been working".
_NOT_A_TITLE_RE = re.compile(
    r"^(?:i|we|my|our|you|your|he|she|they|it|this|that|there|"
    r"have|has|had|am|is|are|was|were|been|being|be|do|does|did|"
    r"will|would|shall|should|can|could|may|might|must)\b",
    re.I,
)
# A letter often refers to the role without naming it: "the advertised role",
# "the position above", "the vacancy mentioned in your email". Recording one of
# those as the job applied for reads as nonsense on the profile.
_UNNAMED_ROLE_RE = re.compile(
    r"^(?:the\s+)?(?:advertised|aforementioned|above|below|mentioned|same|said|open|vacant|"
    r"available|current|following|listed|posted|announced|relevant|suitable|"
    r"aforesaid)(?:\s+(?:position|role|post|job|vacancy|opening|opportunity))?$",
    re.I,
)
# "Subject: Application for Product Manager" captures the whole tail; the role
# is what follows the application phrase.
_POSITION_LEADIN_RE = re.compile(
    r"^(?:application|applying|apply|candidacy|submission)\s+(?:for|to)\s+"
    r"(?:the\s+)?(?:position\s+of\s+|role\s+of\s+|post\s+of\s+)?",
    re.I,
)


@dataclass
class Classification:
    document_type: str          # cv | cover_letter
    confidence: float           # 0-1
    reasons: List[str]

    @property
    def is_cover_letter(self) -> bool:
        return self.document_type == "cover_letter"


def named_as_cover_letter(filename: str) -> bool:
    """True when the filename itself says "cover letter"."""
    return bool(_FILENAME_COVER_RE.search(filename or ""))


def maybe_a_letter_by_name(filename: str) -> bool:
    """A looser hint used only to decide reading order.

    CVs are read before letters so a letter has a candidate to attach to. That
    ordering may be wrong without costing anything - the document's own content
    decides what it is - so short forms and other languages are included here
    that would be too weak to classify on: "cl1.pdf", "soknad.pdf", "motivasjon.pdf".
    """
    return bool(_FILENAME_LETTER_HINT_RE.search(filename or ""))


def classify_document(filename: str, text: str) -> Classification:
    """Decide whether a parsed document is a CV or a cover letter."""
    reasons: List[str] = []
    cover_score = 0.0
    cv_score = 0.0

    named_as_letter = bool(_FILENAME_COVER_RE.search(filename or ""))
    if named_as_letter:
        cover_score += 3.0
        reasons.append("The filename says cover letter.")
    elif _FILENAME_CV_RE.search(filename or ""):
        cv_score += 2.0
        reasons.append("The filename says CV or resume.")

    body = text or ""
    sections = _CV_SECTION_RE.findall(body)
    if len(sections) >= 2 and not named_as_letter:
        # A CV that opens with a covering note ("Dear Hiring Manager, please find
        # my CV below") is still a CV; filing it as a letter loses the candidate.
        reasons.append(f"It has {len(sections)} CV section headings, so it is a CV.")
        return Classification("cv", 0.9, reasons)
    # A letter's salutation is near the top; a CV can mention "Dear" in a quote.
    opening = body[:1200]

    if _SALUTATION_RE.search(opening):
        cover_score += 2.5
        reasons.append("It opens with a salutation.")
    if _APPLY_INTENT_RE.search(opening):
        cover_score += 2.0
        reasons.append("It states an intent to apply.")
    if _CLOSING_RE.search(body[-1200:]):
        cover_score += 1.5
        reasons.append("It ends with a letter closing.")

    if sections:
        cv_score += min(3.0, len(sections) * 1.2)
        reasons.append(f"It has {len(sections)} CV section heading(s).")

    # A letter is prose: long paragraphs, few lines. A CV is a list: many short
    # lines and bullets.
    lines = [ln for ln in body.splitlines() if ln.strip()]
    if lines:
        bullets = sum(1 for ln in lines if ln.lstrip().startswith(("*", "-", "•")))
        average_length = sum(len(ln) for ln in lines) / len(lines)
        if bullets >= 4:
            cv_score += 1.5
            reasons.append(f"It contains {bullets} bullet lines.")
        if average_length > 90 and bullets <= 2:
            cover_score += 1.0
            reasons.append("Its lines read as prose paragraphs.")

    if cover_score > cv_score and cover_score >= 3.0:
        total = cover_score + cv_score
        return Classification("cover_letter", round(cover_score / total, 2) if total else 0.5, reasons)

    total = cover_score + cv_score
    confidence = round(cv_score / total, 2) if total else 0.5
    return Classification("cv", confidence, reasons)


def extract_position_applied(text: str) -> Optional[str]:
    """Pull the role being applied for out of a letter, without a model call.

    Returns ``None`` rather than a guess when no phrasing matches.
    """
    if not text:
        return None

    # The role is named early, in the reference line or opening paragraph.
    head = text[:2500]
    for pattern in _POSITION_PATTERNS:
        match = pattern.search(head)
        if not match:
            continue
        candidate = _clean_position(match.group(1))
        if candidate:
            return candidate
    return None


def _clean_position(raw: str) -> Optional[str]:
    text = " ".join((raw or "").split())
    # Strip the application phrase before trimming, or "Application for X"
    # would reduce to "Application".
    text = _POSITION_LEADIN_RE.sub("", text)
    text = _POSITION_TRIM_RE.sub("", text)
    text = _POSITION_NOISE_RE.sub("", text)
    text = text.strip(" .,;:-–—\"'()")

    if len(text) < 3 or len(text) > 90:
        return None
    if _NOT_A_TITLE_RE.match(text) or _UNNAMED_ROLE_RE.match(text):
        return None
    # A line of mostly non-letters is a reference number, not a job title.
    letters = sum(1 for c in text if c.isalpha())
    if letters < max(3, len(text) * 0.5):
        return None
    # Guard against capturing a whole sentence.
    if len(text.split()) > 10:
        return None
    return text
