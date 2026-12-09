"""Stage 3c: turn the model's skills into skill rows.

Each skill is canonicalised, spelling duplicates are dropped, and every one is
looked for in the CV, because a skill the document does not contain is the
failure mode that matters most to a recruiter.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.core.security import strip_html
from backend.schemas.cv import CVExtraction
from backend.services.normalization.skills import (
    concrete_skills_in_text,
    is_generic_fragment,
    languages_listed_in_text,
    looks_like_prose,
    normalize_skill_with_category,
    redundant_variant_names,
    skill_appears_in_text,
    skills_in_parentheses,
    skills_listed_in_text,
    split_compound_skill,
    split_language_level,
)


def _build_skill_rows(
    extraction: CVExtraction, source_text: Optional[str] = None
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Canonicalise skills, drop spelling duplicates, and verify each against the CV.

    Returns ``(rows, unverified)``. A skill the model produced that appears
    nowhere in the source document is discarded rather than stored: skills carry
    the largest single weight in the ATS score, so an invented one would inflate
    a candidate's ranking. The discarded names are reported for review.

    A word lifted out of a sentence - "screened", "actionable" - passes that
    check, since it really is in the document, and is dropped on its shape
    instead. Nothing is reported for those: they were never a skill to lose.
    """
    seen: set[str] = set()
    rows: List[Dict[str, Any]] = []
    unverified: List[str] = []

    # How well a language is spoken belongs beside it, not inside its name:
    # stored as "English - Native" it matched no vacancy asking for English.
    levels: Dict[str, str] = {}

    def without_level(raw: str) -> str:
        name, level = split_language_level(raw)
        if level:
            levels[name.lower()] = level
        return name

    pairs = [
        (part, declared_category)
        for raw, declared_category in extraction.skills.all_pairs()
        for part in split_compound_skill(without_level(raw))
    ]
    # "CRM (Salesforce)" names two things; cleaning keeps only the first.
    pairs += [
        (inside, None)
        for raw, _ in extraction.skills.all_pairs()
        for inside in skills_in_parentheses(raw)
    ]
    # The CV's own languages section, which a model fills unreliably.
    for name, level in languages_listed_in_text(source_text):
        if level:
            levels.setdefault(name.lower(), level)
        pairs.append((name, "languages"))
    # The CV's own skills list: a word the candidate put there is a claim, however
    # it is spelt, so it is never dropped as prose below.
    listed = [part for item in skills_listed_in_text(source_text) for part in split_compound_skill(item)]
    claimed = {strip_html(item).strip().lower() for item in listed}
    pairs += [(part, None) for part in listed]
    # Tools named only in the experience bullets. Last, so that a skill already
    # worded by the model or by the CV's own list keeps the evidence recorded
    # beside it: the first spelling to arrive is the one stored.
    pairs += concrete_skills_in_text(source_text)
    # Markup comes off here, where every source meets: a CV can carry
    # "<iframe ...>" as literal text in its own skills list as readily as a
    # model can return it. Both the canonical name and the wording recorded
    # beside it are derived from `raw`, so one strip covers the pair.
    pairs = [(strip_html(raw), declared_category) for raw, declared_category in pairs]
    for raw, declared_category in pairs:
        canonical, category, recognised = normalize_skill_with_category(raw, declared_category)
        if not canonical:
            continue
        if not recognised and looks_like_prose(canonical) and not (
            raw.strip().lower() in claimed or canonical.lower() in claimed
        ):
            continue
        key = canonical.lower()
        if key in seen:
            continue
        seen.add(key)

        if source_text and not skill_appears_in_text(canonical, raw, source_text):
            unverified.append(canonical)
            continue

        rows.append(
            {
                "name": canonical,
                "name_normalized": key,
                "category": category,
                "proficiency": levels.get(key) if category == "languages" else None,
                # The exact wording used on the CV, so the recruiter can trace it.
                "evidence": raw if raw.strip().lower() != canonical.lower() else None,
                "recognised": recognised,
            }
        )

    # A generic word left behind by a split is not a skill of its own once the
    # phrase it came from is on the profile too.
    names = [row["name"] for row in rows]
    rows = [row for row in rows if not is_generic_fragment(row["name"], names)]

    # The same skill twice, once said more fully: "Business Case" beside the
    # "Business Case Modeling" the CV also lists.
    redundant = {
        name.lower()
        for name in redundant_variant_names(
            [(row["name"], bool(row["recognised"])) for row in rows]
        )
    }
    rows = [row for row in rows if row["name"].lower() not in redundant]
    return rows, unverified
