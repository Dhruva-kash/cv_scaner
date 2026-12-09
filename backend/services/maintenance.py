"""Repairs a stored database needs after the rules that filled it changed.

A release can improve how a CV is read without the CV being read again:
relevant experience that used to be the model's own figure and could exceed the
total, a skill named in a sentence rather than in a skills list, a skill filed
under the wrong heading. Each pass here re-derives from text already stored, so
none of them calls the model and none of them needs the original file.

They used to run on every launch, over every candidate. That is work whose cost
grows with the database and whose outcome cannot change until the rules do, so
the database now records which version of the rules it has already been
through, and the passes are skipped while it is current. On the launch after an
upgrade they run once, as they are meant to.

The version is mostly worked out rather than remembered: it carries the scoring
engine's version and the size of the canonical skill table, because adding a
skill to that table is exactly the change that should send the passes round
again. ``RULES_VERSION`` is there for a change that alters neither - a better
boundary rule, a new category - and has to be stepped by hand.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.core.logging_config import get_logger
from backend.models.entities import AppState

logger = get_logger(__name__)

# Step this when a rule changes that neither the engine version nor the number
# of canonical skills would show.
RULES_VERSION = 1

STATE_KEY = "maintenance_version"


def current_version() -> str:
    """What this build's rules amount to, as one short string."""
    from backend.services.ats.scoring import ENGINE_VERSION
    from backend.services.normalization.skills import CANONICAL_SKILLS

    return f"{RULES_VERSION}.{ENGINE_VERSION}.{len(CANONICAL_SKILLS)}"


def recorded_version(session: Session) -> Optional[str]:
    """The version this database was last taken through, if any."""
    row = session.get(AppState, STATE_KEY)
    return row.value if row else None


def _record(session: Session, version: str) -> None:
    row = session.get(AppState, STATE_KEY)
    if row is None:
        session.add(AppState(key=STATE_KEY, value=version))
    else:
        row.value = version


def run_startup_maintenance(session: Session, *, force: bool = False) -> Dict[str, Any]:
    """Bring a stored database up to this build's rules, once.

    Returns what it did, so the caller can say so in the log. ``force`` runs
    the passes whatever the database has been through, which is what the test
    suite and a support request need.
    """
    version = current_version()
    seen = recorded_version(session)

    if not force and seen == version:
        logger.debug("Maintenance passes skipped: the database is already at %s.", version)
        return {"ran": False, "version": version, "reason": "already current"}

    from backend.services.extraction.persistence import (
        rederive_skills,
        refresh_relevant_experience,
        refresh_skill_categories,
    )
    from backend.services.matching.service import rescore_candidates

    changed = refresh_relevant_experience(session)
    # Skills read again out of the text already stored, so a rule that improves
    # reaches a profile read before it existed. A CV that named a tool in a
    # sentence rather than in its skills list was missed; re-reading the CV
    # would cost the better part of an hour, and this costs no model call.
    rebuilt = rederive_skills(session)
    # Skills filed under the wrong heading by an earlier release, or by a model
    # that put everything under "technical". After the rebuild, so the pass
    # with the careful rules has the last word.
    refiled = refresh_skill_categories(session)
    # One recalculation for both: skills carry the largest single weight in the
    # score, so a profile whose skills moved has a stale score just as surely
    # as one whose experience did.
    stale = sorted({*changed, *rebuilt["changed"]})
    jobs = rescore_candidates(session, stale) if stale else 0

    _record(session, version)

    if changed:
        logger.info(
            "Relevant experience re-derived from employment dates for %d candidate(s).",
            len(changed),
        )
    if rebuilt["profiles_changed"]:
        logger.info(
            "Skills read again from stored text for %d profile(s): %d added, %d removed, "
            "%d re-filed.",
            rebuilt["profiles_changed"], rebuilt["added"], rebuilt["removed"], rebuilt["refiled"],
        )
    if refiled:
        logger.info("Re-filed %d stored skill(s) into the category that fits them.", refiled)
    if stale:
        logger.info(
            "Scores against %d job(s) recalculated for %d candidate(s) whose experience "
            "or skills moved.",
            jobs, len(stale),
        )
    logger.info(
        "Maintenance passes finished; this database is now at %s%s.",
        version, f" (was {seen})" if seen else "",
    )

    return {
        "ran": True,
        "version": version,
        "previous": seen,
        "experience_changed": len(changed),
        "profiles_changed": rebuilt["profiles_changed"],
        "skills_refiled": refiled,
        "rescored": len(stale),
        "scores_written": jobs,
    }
