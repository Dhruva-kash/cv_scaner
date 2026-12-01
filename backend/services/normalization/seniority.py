"""Seniority inference from job titles.

Used both for the candidate's current level and for the JD requirement, so the
two are compared on the same scale.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

SENIORITY_RANKS: Dict[str, int] = {
    "Intern": 1,
    "Junior": 2,
    "Mid": 3,
    "Senior": 4,
    "Lead": 5,
    "Manager": 6,
    "Director": 7,
    "Executive": 8,
}

# Ordered most senior first: "Senior Engineering Manager" is a Manager role.
_TITLE_PATTERNS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Executive", (
        r"\bchief\b", r"\bc[teofi]o\b", r"\bcxo\b", r"\bvice\s+president\b", r"\bvp\b",
        r"\bpresident\b", r"\bpartner\b", r"\bfounder\b", r"\bco-?founder\b", r"\bmanaging\s+director\b",
    )),
    ("Director", (r"\bdirector\b", r"\bhead\s+of\b", r"\bhead,\b")),
    ("Manager", (
        r"\bmanager\b", r"\bmanaging\b", r"\bsupervisor\b", r"\bteam\s+lead(?:er)?\b",
        r"\bengineering\s+lead\b", r"\bgroup\s+lead\b",
    )),
    ("Lead", (
        r"\blead\b", r"\bprincipal\b", r"\bstaff\s+(?:engineer|scientist|developer)\b",
        r"\barchitect\b", r"\bdistinguished\b",
    )),
    ("Senior", (r"\bsenior\b", r"\bsr\.?\b", r"\bsnr\b", r"\bspecialist\b", r"\bexpert\b")),
    ("Junior", (
        r"\bjunior\b", r"\bjr\.?\b", r"\bentry[\s-]level\b", r"\bgraduate\b", r"\btrainee\b",
        r"\bassociate\s+(?:engineer|developer|analyst|consultant)\b", r"\bfresher\b", r"\bapprentice\b",
    )),
    ("Intern", (r"\bintern\b", r"\binternship\b", r"\bstudent\s+(?:assistant|worker)\b")),
]

_COMPILED: List[Tuple[str, Tuple[re.Pattern[str], ...]]] = [
    (level, tuple(re.compile(p, re.I) for p in patterns)) for level, patterns in _TITLE_PATTERNS
]


@lru_cache(maxsize=4096)
def seniority_from_title(title: Optional[str]) -> Optional[str]:
    """Classify a job title. Returns ``None`` when the title carries no signal."""
    if not title or not title.strip():
        return None
    text = title.strip()
    for level, patterns in _COMPILED:
        if any(p.search(text) for p in patterns):
            return level
    return None


def seniority_rank(level: Optional[str]) -> int:
    return SENIORITY_RANKS.get(level or "", 0)


def infer_seniority(
    current_title: Optional[str], total_experience_years: Optional[float]
) -> Optional[str]:
    """Prefer the stated title; fall back to experience only when the title is silent.

    The experience fallback is a coarse band, and it never overrides an explicit
    title, so "Junior Developer, 9 years" stays Junior.
    """
    from_title = seniority_from_title(current_title)
    if from_title:
        return from_title
    if total_experience_years is None:
        return None
    if total_experience_years < 1.5:
        return "Junior"
    if total_experience_years < 4:
        return "Mid"
    if total_experience_years < 8:
        return "Senior"
    return "Lead"
