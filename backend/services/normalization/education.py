"""Education normalisation and ranking (requirement 37).

"B.Tech", "Bachelor of Technology" and "B Tech" become one qualification with a
comparable rank, so a JD asking for a bachelor's degree matches all three.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

# level name -> numeric rank used for "at least a bachelor's" comparisons
EDUCATION_RANKS: Dict[str, int] = {
    "Doctorate": 6,
    "Masters": 5,
    "MBA": 5,
    "Postgraduate Diploma": 4,
    "Bachelors": 3,
    "Diploma": 2,
    "Certificate": 1,
    "High School": 1,
    "Unknown": 0,
}

# Ordered longest-first within each level so "Master of Business Administration"
# is tested before "Master".
_DEGREE_PATTERNS: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("Doctorate", "Doctor of Philosophy", (
        "doctor of philosophy", "ph.d", "phd", "ph d", "doctorate", "dphil", "doctoral",
        "d.sc", "doctor of science", "md", "doctor of medicine", "ed.d",
    )),
    ("MBA", "Master of Business Administration", (
        "master of business administration", "mba", "m.b.a", "executive mba", "emba", "pgdm",
        "post graduate diploma in management",
    )),
    ("Masters", "Master of Technology", ("master of technology", "m.tech", "mtech", "m tech")),
    ("Masters", "Master of Science", ("master of science", "m.sc", "msc", "m sc", "ms in", "m.s.")),
    ("Masters", "Master of Engineering", ("master of engineering", "m.e.", "meng", "m.eng")),
    ("Masters", "Master of Arts", ("master of arts", "m.a.", "ma in", "mphil", "m.phil")),
    ("Masters", "Master of Computer Applications", ("master of computer applications", "mca", "m.c.a")),
    ("Masters", "Master of Commerce", ("master of commerce", "m.com", "mcom")),
    ("Masters", "Master", ("masters", "master's", "master ", "postgraduate degree", "post graduate degree")),
    ("Postgraduate Diploma", "Postgraduate Diploma", (
        "postgraduate diploma", "post graduate diploma", "pg diploma", "pgd",
    )),
    ("Bachelors", "Bachelor of Technology", ("bachelor of technology", "b.tech", "btech", "b tech")),
    ("Bachelors", "Bachelor of Engineering", ("bachelor of engineering", "b.e.", "b.eng", "beng")),
    ("Bachelors", "Bachelor of Science", ("bachelor of science", "b.sc", "bsc", "b sc", "bs in", "b.s.")),
    ("Bachelors", "Bachelor of Arts", ("bachelor of arts", "b.a.", "ba in", "ba (")),
    ("Bachelors", "Bachelor of Computer Applications", ("bachelor of computer applications", "bca", "b.c.a")),
    ("Bachelors", "Bachelor of Commerce", ("bachelor of commerce", "b.com", "bcom")),
    ("Bachelors", "Bachelor of Business Administration", ("bachelor of business administration", "bba", "b.b.a")),
    ("Bachelors", "Bachelor", ("bachelors", "bachelor's", "bachelor", "undergraduate degree", "honours degree", "hons")),
    ("Diploma", "Diploma", ("diploma", "associate degree", "associate's degree", "foundation degree", "hnd")),
    ("Certificate", "Certificate", ("certificate", "certification course", "nanodegree")),
    ("High School", "High School", (
        "high school", "secondary school", "a-levels", "a levels", "gcse",
        "higher secondary", "hsc", "ssc", "12th", "10th", "matriculation", "baccalaureate",
    )),
]

_SPECIALIZATION_RE = re.compile(
    r"\b(?:in|of|,)\s+([A-Za-z][A-Za-z&/\s-]{2,60})$", re.I
)


def _compile_patterns() -> List[Tuple[str, str, Tuple[re.Pattern[str], ...]]]:
    """Compile each alias with alphanumeric boundaries on both sides.

    Plain substring matching is wrong here: "diploma in mechanical" contains the
    literal "ma in", which would otherwise be read as a Master of Arts.
    """
    compiled: List[Tuple[str, str, Tuple[re.Pattern[str], ...]]] = []
    for level, canonical, patterns in _DEGREE_PATTERNS:
        regexes = tuple(
            re.compile(rf"(?<![a-z0-9]){re.escape(pattern.strip())}(?![a-z0-9])", re.I)
            for pattern in patterns
        )
        compiled.append((level, canonical, regexes))
    return compiled


_COMPILED_PATTERNS = _compile_patterns()


@lru_cache(maxsize=4096)
def normalize_degree(raw: Optional[str]) -> Tuple[str, str, int]:
    """Return ``(qualification_level, canonical_degree, rank)``.

    Unrecognised text yields ``("Unknown", cleaned_text, 0)`` rather than a guess.
    """
    if not raw or not raw.strip():
        return "Unknown", "", 0

    text = " ".join(raw.split())
    haystack = text.lower()

    for level, canonical, regexes in _COMPILED_PATTERNS:
        for regex in regexes:
            if regex.search(haystack):
                return level, canonical, EDUCATION_RANKS[level]

    return "Unknown", text[:160], 0


# Filler that surrounds a subject but is not part of it.
_SPEC_NOISE_RE = re.compile(
    r"\b(?:hons?|honours|honors|with\s+distinction|first\s+class|degree|programme|program)\b",
    re.I,
)
_BRACKET_RE = re.compile(r"[\(\)\[\]]")


def extract_specialization(degree_text: Optional[str], explicit: Optional[str]) -> Optional[str]:
    """Determine the field of study.

    Handles the explicit field, "B.Tech in Computer Science", and the bare
    "MSc Data Science" form where the subject simply follows the degree name.
    """
    if explicit and explicit.strip():
        return " ".join(explicit.split())[:160]
    if not degree_text:
        return None

    text = " ".join(degree_text.split())

    match = _SPECIALIZATION_RE.search(text)
    if match:
        candidate = _tidy_specialization(match.group(1))
        if candidate and normalize_degree(candidate)[0] == "Unknown":
            return candidate

    # "MSc Data Science": strip the matched degree alias and keep the remainder.
    level, _, _ = normalize_degree(text)
    if level != "Unknown":
        remainder = text
        for _, _, regexes in _COMPILED_PATTERNS:
            for regex in regexes:
                remainder = regex.sub(" ", remainder)
        remainder = _tidy_specialization(remainder)
        # Two characters is not a subject; "in"/"of" left over is not either.
        if remainder and len(remainder) > 2 and normalize_degree(remainder)[0] == "Unknown":
            return remainder
    return None


def _tidy_specialization(raw: str) -> Optional[str]:
    text = _BRACKET_RE.sub(" ", raw)
    text = _SPEC_NOISE_RE.sub(" ", text)
    text = re.sub(r"^\s*(?:in|of|,)\s+", "", text.strip(), flags=re.I)
    text = " ".join(text.split()).strip(" .,;:-")
    return text[:160] if text else None


def rank_for_level(level: Optional[str]) -> int:
    if not level:
        return 0
    return EDUCATION_RANKS.get(level, 0)


def parse_requirement_level(requirement: str) -> int:
    """Read the minimum level out of a JD line such as "Bachelor's in CS or equivalent"."""
    level, _, rank = normalize_degree(requirement)
    return rank if level != "Unknown" else 0


def format_qualification(
    level: Optional[str],
    degree: Optional[str],
    specialization: Optional[str],
    institution: Optional[str] = None,
    year: Optional[int] = None,
) -> str:
    """One readable line for a qualification, e.g. "MSc Data Science, Edinburgh, 2018".

    Prefers what the CV actually wrote over the normalised level, because a
    recruiter recognises "B.Tech" faster than "Bachelors".
    """
    head = (degree or "").strip() or (level or "").strip() or "Qualification not stated"

    # Only append the subject when the degree line does not already carry it.
    if specialization and specialization.lower() not in head.lower():
        head = f"{head} in {specialization}"

    parts = [head]
    if institution:
        parts.append(institution)
    if year:
        parts.append(str(year))
    return ", ".join(parts)


def top_education(entries: List[Any], limit: int = 2) -> List[Dict[str, Any]]:
    """The highest ``limit`` qualifications, strongest first.

    Takes ORM ``Education`` rows. Ranking is by qualification level, then by the
    later graduation year, so a Masters always precedes a Bachelors.
    """
    ranked = sorted(
        entries,
        key=lambda e: (
            int(getattr(e, "level_rank", 0) or 0),
            int(getattr(e, "graduation_year", 0) or 0),
        ),
        reverse=True,
    )

    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for entry in ranked:
        label = format_qualification(
            getattr(entry, "qualification_level", None),
            getattr(entry, "degree", None),
            getattr(entry, "specialization", None),
        )
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "level": getattr(entry, "qualification_level", None) or "Unknown",
                "level_rank": int(getattr(entry, "level_rank", 0) or 0),
                "degree": getattr(entry, "degree", None),
                "specialization": getattr(entry, "specialization", None),
                "institution": getattr(entry, "institution", None),
                "graduation_year": getattr(entry, "graduation_year", None),
                "label": label,
                "full_label": format_qualification(
                    getattr(entry, "qualification_level", None),
                    getattr(entry, "degree", None),
                    getattr(entry, "specialization", None),
                    getattr(entry, "institution", None),
                    getattr(entry, "graduation_year", None),
                ),
            }
        )
        if len(out) >= limit:
            break
    return out


def highest_education(entries: List[Dict[str, object]]) -> Optional[Dict[str, object]]:
    """Pick the highest-ranked entry, breaking ties on the later graduation year."""
    if not entries:
        return None

    def sort_key(entry: Dict[str, object]):
        rank = int(entry.get("level_rank") or 0)
        year = entry.get("graduation_year")
        return (rank, int(year) if isinstance(year, int) else 0)

    return max(entries, key=sort_key)
