"""Stage 4: write the candidate to the database.

Also the repair passes that re-derive stored profiles when a rule improves:
they re-read the text already held rather than the CV, so they cost no model
call. ``backend/services/maintenance.py`` decides when they run.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError
from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session, selectinload

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.core.security import strip_html
from backend.models.entities import (
    AuditLog,
    Candidate,
    CandidateAttribute,
    Certification,
    DataQualityFlag,
    Education,
    Employment,
    Skill,
    SourceDocument,
    SourceEvidence,
)
from backend.schemas.cv import CVExtraction
from backend.services.extraction.education_rows import (
    _build_education_rows,
    _degree_from_text,
    _lone_year_is_graduation,
)
from backend.services.extraction.employment_rows import (
    _build_employment_rows,
    _demote_odd_job_buckets,
    _restore_same_job_at_another_level,
)
from backend.services.extraction.evidence import (
    _evidence_from_text,
    _mean_confidence,
    _verify_evidence,
)
from backend.services.extraction.profile_fields import (
    _contact_from_text,
    _display_name,
    _facts_not_in_text,
    _name_as_written,
    _pick_current_role,
    _relevant_experience,
    _settle_contact,
    _stated_years,
)
from backend.services.extraction.skill_rows import _build_skill_rows
from backend.services.extraction.source_text import ends_after_today
from backend.services.normalization.dates import (
    compute_experience,
    relevant_intervals,
    stored_interval,
    total_months,
)
from backend.services.normalization.education import highest_education, normalize_degree
from backend.services.normalization.seniority import infer_seniority
from backend.services.normalization.skills import normalize_skill
from backend.services.normalization.validators import (
    QualityFlag,
    check_candidate_quality,
    normalize_phone,
    validate_email,
    validate_url,
)

logger = get_logger(__name__)


def next_candidate_code(session: Session) -> str:
    """Allocate the next CAND-000NN code, never one a removed candidate had.

    Codes used to follow the row id, which SQLite reuses once the newest row is
    deleted: the next CV would have taken over a removed person's code, and
    with it their exports and notes. The highest code ever issued, removed ones
    included (they stay in the audit log), sets the next one.
    """
    def number(code: Any) -> Any:
        return cast(func.substr(code, 6), Integer)

    current = session.execute(select(func.max(number(Candidate.candidate_code)))).scalar() or 0
    removed = session.execute(
        select(func.max(number(func.json_extract(AuditLog.detail, "$.candidate_code"))))
        .where(AuditLog.entity_type == "candidate", AuditLog.action == "removed")
    ).scalar() or 0
    return f"CAND-{max(current, removed) + 1:05d}"


def persist_candidate(
    session: Session,
    *,
    document: SourceDocument,
    extraction: CVExtraction,
    meta: Dict[str, Any],
    injection_flags: List[str],
    existing: Optional[Candidate] = None,
) -> Tuple[Candidate, List[str]]:
    """Write (or overwrite) one candidate and its child rows."""
    settings = get_settings()
    warnings: List[str] = list(meta.get("warnings", []))

    employment_rows = _build_employment_rows(extraction, document.text_content)
    education_rows = _build_education_rows(extraction, document.text_content)
    skill_rows, unverified_skills = _build_skill_rows(extraction, document.text_content)

    experience = compute_experience(employment_rows)
    computed_years = experience["total_years"] or None
    stated_years = _stated_years(extraction.professional.total_experience_years, document.text_content)

    # Dates are evidence; a stated figure is a claim. Prefer the computation and
    # fall back to the claim only when no role carried usable dates.
    total_experience = computed_years if computed_years else stated_years
    relevant_experience = _relevant_experience(
        experience,
        _stated_years(extraction.professional.relevant_experience_years, document.text_content),
        total_experience,
    )

    current_title, current_company = _pick_current_role(employment_rows, extraction)
    seniority = infer_seniority(current_title, total_experience)

    top_education = highest_education(education_rows)
    # The document is the authority on how to reach the candidate.
    found_emails, found_phones = _contact_from_text(document.text_content)
    email, email_fix = _settle_contact(
        extraction.candidate.email, found_emails, validate_email
    )
    phone_normalized, phone_fix = _settle_contact(
        strip_html(extraction.candidate.phone)[:64] or None, found_phones, normalize_phone
    )
    phone_raw = strip_html(extraction.candidate.phone)[:64] or None
    if phone_fix:
        phone_raw = phone_normalized

    candidate = existing or Candidate(candidate_code=next_candidate_code(session))
    if existing is not None:
        _clear_children(session, existing)

    candidate.source_document_id = document.id
    candidate.name = _display_name(
        _name_as_written(strip_html(extraction.candidate.name)[:200], document.text_content)
    ) or None
    candidate.email = email
    candidate.phone = phone_raw
    candidate.phone_normalized = phone_normalized or normalize_phone(phone_raw)
    candidate.location = strip_html(extraction.candidate.location)[:200] or None
    candidate.linkedin = validate_url(extraction.candidate.linkedin, "linkedin")
    candidate.portfolio = validate_url(extraction.candidate.portfolio)
    candidate.website = validate_url(extraction.candidate.website)

    candidate.current_job_title = current_title
    candidate.current_company = current_company
    candidate.total_experience_years = total_experience
    candidate.computed_experience_years = computed_years
    candidate.relevant_experience_years = relevant_experience
    candidate.seniority_level = seniority
    candidate.career_progression = strip_html(extraction.professional.career_progression) or None
    candidate.professional_summary = strip_html(extraction.professional.professional_summary) or None
    candidate.notice_period = strip_html(extraction.professional.notice_period)[:80] or None

    if top_education:
        candidate.highest_qualification = top_education.get("qualification_level")
        candidate.highest_degree = top_education.get("degree")
        candidate.highest_specialization = top_education.get("specialization")
        candidate.highest_institution = top_education.get("institution")
        candidate.graduation_year = top_education.get("graduation_year")
        candidate.education_rank = int(top_education.get("level_rank") or 0)
    else:
        candidate.highest_qualification = None
        candidate.education_rank = 0

    # Where each fact sits in the document, found in code; also the figure
    # behind the profile's confidence.
    located = _evidence_from_text(
        extraction, employment_rows, education_rows, document.text_content
    )

    candidate.processing_status = "success"
    candidate.extraction_model = meta.get("model")
    candidate.extraction_version = settings.extraction_version
    candidate.extraction_confidence = _mean_confidence(located)
    candidate.injection_flags = injection_flags
    candidate.raw_extraction = extraction.model_dump(mode="json")
    candidate.updated_at = datetime.now(timezone.utc)

    if candidate.id is None:
        session.add(candidate)
    session.flush()

    for row in education_rows:
        session.add(Education(candidate_id=candidate.id, **row))

    for row in employment_rows:
        # "dates_backwards" is for the quality flag above, not a column.
        session.add(Employment(candidate_id=candidate.id,
                               **{k: v for k, v in row.items() if k != "dates_backwards"}))

    for row in skill_rows:
        row.pop("recognised", None)
        session.add(Skill(candidate_id=candidate.id, **row))

    for entry in extraction.certifications:
        name = strip_html(entry.name)[:300]
        if not name:
            continue
        session.add(
            Certification(
                candidate_id=candidate.id,
                name=name,
                name_normalized=name.lower(),
                issuer=strip_html(entry.issuer)[:200] or None,
                year=entry.year,
                identifier=strip_html(entry.identifier)[:120] or None,
                evidence=strip_html(entry.evidence)[:1000] or None,
            )
        )

    _persist_attributes(session, candidate.id, extraction, employment_rows)

    for item in located[:60]:
        session.add(
            SourceEvidence(
                candidate_id=candidate.id,
                field=strip_html(item["field"])[:80],
                value=strip_html(item["value"])[:500] or None,
                evidence=strip_html(item["evidence"])[:1500] or None,
                confidence=item["confidence"],
                verified_in_text=_verify_evidence(item["evidence"], document.text_content),
            )
        )

    # A computed number is worth more to the recruiter than a claimed one, so
    # record how it was derived.
    if computed_years:
        session.add(
            SourceEvidence(
                candidate_id=candidate.id,
                field="total_experience_years_computed",
                value=f"{computed_years:g}",
                evidence=(
                    f"Calculated by merging {experience['dated_roles']} dated employment period(s) "
                    f"totalling {experience['total_months']} months. Overlapping roles counted once."
                ),
                confidence=0.95 if not experience["undated_roles"] else 0.75,
                verified_in_text=True,
            )
        )

    flags = check_candidate_quality(
        stated_experience=stated_years,
        computed_experience=computed_years,
        computed_span=experience["span_years"],
        employment_rows=employment_rows,
        education_rows=education_rows,
        email=email,
        raw_email=extraction.candidate.email,
        phone=candidate.phone_normalized,
        name=candidate.name,
        skills_count=len(skill_rows),
        undated_roles=int(experience["undated_roles"]),
        gap_months=int(experience["gap_months"]),
    )
    if injection_flags:
        flags.append(
            QualityFlag(
                "prompt_injection_attempt",
                "warning",
                (
                    f"This CV contains {len(injection_flags)} passage(s) written to influence an automated "
                    "screener. They were removed before analysis. Review the original document."
                ),
                "document",
            )
        )
    if unverified_skills:
        flags.append(
            QualityFlag(
                "unverified_skills_removed",
                "warning",
                (
                    f"The model produced {len(unverified_skills)} skill(s) that do not appear anywhere in "
                    f"the CV text, so they were discarded rather than scored: "
                    f"{', '.join(unverified_skills[:12])}"
                    + (f" and {len(unverified_skills) - 12} more." if len(unverified_skills) > 12 else ".")
                    + " Consider a larger local model if this happens often."
                ),
                "skills",
            )
        )
    missing_facts = _facts_not_in_text(employment_rows, education_rows, document.text_content)
    if missing_facts:
        flags.append(
            QualityFlag(
                "facts_not_in_text",
                "warning",
                (
                    f"{len(missing_facts)} detail(s) on this profile appear nowhere in the CV text, "
                    "so check them against the document before using them: "
                    f"{'; '.join(missing_facts[:8])}"
                    + (f" and {len(missing_facts) - 8} more." if len(missing_facts) > 8 else ".")
                ),
                "employment",
            )
        )

    backwards = [
        row for row in employment_rows if row.get("dates_backwards")
    ]
    if backwards:
        named = ", ".join(
            f"{row.get('job_title') or 'a role'} at {row.get('company') or 'an employer'} "
            f"({row.get('start_date_raw')} to {row.get('end_date_raw')})"
            for row in backwards[:3]
        )
        flags.append(
            QualityFlag(
                "dates_run_backwards",
                "warning",
                (
                    f"{len(backwards)} role(s) have an end date before the start date, which is "
                    f"usually a typo on the CV: {named}. The months were counted as if the dates "
                    "were the other way round; check them before trusting the experience total."
                ),
                "employment",
            )
        )

    corrections = [fix for fix in (email_fix, phone_fix) if fix]
    if corrections:
        flags.append(
            QualityFlag(
                "contact_taken_from_the_document",
                "info",
                (
                    "The model's version of a contact detail did not match the CV, so the "
                    f"document's own wording was kept: {'; '.join(corrections)}."
                ),
                "contact",
            )
        )

    for flag in flags:
        session.add(DataQualityFlag(candidate_id=candidate.id, **flag.to_dict()))

    warnings.extend(f.message for f in flags if f.severity == "warning")
    return candidate, warnings


def _clear_children(session: Session, candidate: Candidate) -> None:
    """Remove derived rows before a reprocess so nothing is duplicated."""
    for model in (Education, Employment, Skill, Certification, CandidateAttribute, SourceEvidence, DataQualityFlag):
        session.query(model).filter(model.candidate_id == candidate.id).delete(synchronize_session=False)
    session.flush()


def refresh_relevant_experience(session: Session) -> List[int]:
    """Re-derive stored candidates' relevant experience from their saved dates.

    Earlier versions stored the model's own relevant-experience figure, which
    was often higher than the total. Each role is counted over the same months
    it was counted with at extraction, so the result agrees with the stored
    total. No CV is re-read and no model is called; running it twice changes
    nothing. Returns the ids of candidates whose figure changed.
    """
    candidates = session.execute(
        select(Candidate)
        .options(selectinload(Candidate.employment))
        .where(Candidate.processing_status == "success")
    ).scalars().all()

    changed: List[int] = []
    for candidate in candidates:
        # Stored flags get the same corrections as a CV read today.
        roles = [
            {"job_title": role.job_title, "company": role.company, "is_relevant": role.is_relevant}
            for role in candidate.employment
        ]
        _restore_same_job_at_another_level(roles)
        _demote_odd_job_buckets(roles)
        for role, row in zip(candidate.employment, roles):
            if role.is_relevant is not row["is_relevant"]:
                role.is_relevant = row["is_relevant"]

        flagged = []
        for role in candidate.employment:
            interval = stored_interval(role.start_date, role.duration_months)
            if interval:
                flagged.append((interval[0], interval[1], role.is_relevant))

        current = candidate.relevant_experience_years
        if flagged:
            months = total_months(relevant_intervals(flagged))
            value = round(months / 12.0, 2) if months else None
        elif current is not None and candidate.total_experience_years is not None:
            value = min(current, candidate.total_experience_years)
        else:
            value = current

        if value != current:
            candidate.relevant_experience_years = value
            changed.append(candidate.id)

    session.flush()
    return changed


def refresh_skill_categories(session: Session) -> int:
    """Re-file stored skills into today's categories. Returns how many moved.

    The canonical table is authoritative, so a skill it recognises is filed
    where it says. Everything else keeps the category the reading gave it,
    unless that category is "technical" - the old catch-all, which carries no
    opinion - in which case the wording decides. Guessing from the wording
    alone is what must not happen here: it reads "English - Native" as business
    knowledge, and this runs at every launch, so it would undo a category the
    model had right every time the application started.

    Only the category is touched: the name and the wording the CV used stay as
    they were read. No CV is re-read and no model is called, and running it
    twice changes nothing.
    """
    skills = session.execute(select(Skill)).scalars().all()
    # (candidate, normalised name, category) is unique, so a move must not land
    # on a row that is already there.
    taken = {(s.candidate_id, s.name_normalized, s.category) for s in skills}

    moved = 0
    for skill in skills:
        canonical, category, recognised = normalize_skill(skill.name)
        if not category or category == skill.category:
            continue
        if not recognised and skill.category != "technical":
            continue
        target = (skill.candidate_id, skill.name_normalized, category)
        if target in taken:
            continue
        taken.discard((skill.candidate_id, skill.name_normalized, skill.category))
        taken.add(target)
        skill.category = category
        moved += 1

    if moved:
        session.flush()
    return moved


def fill_profile_gaps(session: Session) -> Dict[str, int]:
    """Apply today's date and qualification rules to profiles already stored.

    Three gaps, all answered by the document already held: a role whose end
    date has not arrived yet is marked current, a qualification with no name
    takes the one printed on its CV line, and a qualification whose only year
    was filed as its start gets it moved to graduation where the CV means that.

    Only empty or demonstrably wrong fields are touched - nothing a reading
    settled is overwritten - and no CV is re-read. Running it twice changes
    nothing the second time.
    """
    changes = {"roles_now_current": 0, "degrees_named": 0, "years_moved": 0}

    for candidate in session.execute(select(Candidate)).scalars().all():
        document = candidate.source_document
        text = document.text_content if document is not None else None

        for role in candidate.employment:
            if role.is_current or not ends_after_today(role.end_date_raw):
                continue
            role.is_current = True
            changes["roles_now_current"] += 1

        for degree in candidate.education:
            if not (degree.degree or "").strip():
                found = _degree_from_text(degree, text)
                if found:
                    level, canonical, rank = normalize_degree(found)
                    degree.degree = found[:200]
                    degree.degree_normalized = canonical or None
                    degree.qualification_level = level
                    degree.level_rank = rank
                    changes["degrees_named"] += 1
            if degree.graduation_year is None and _lone_year_is_graduation(degree, text):
                degree.graduation_year, degree.start_year = degree.start_year, None
                changes["years_moved"] += 1

    session.flush()
    return changes


def rederive_skills(session: Session) -> Dict[str, Any]:
    """Read every stored profile's skills again out of the text already held.

    Skills are the one part of an extraction that needs no model to rebuild:
    they come from what the model listed, from the CV's own skills list and
    from the document text, and all three of those are stored. So a rule that
    improves - a heading the list scanner now stops at, a word it no longer
    mistakes for a skill - reaches profiles read months ago in seconds, where
    re-reading a CV costs the better part of an hour.

    Nothing else on a profile is touched, a candidate whose stored reading
    cannot be rebuilt is left exactly as it was, and running it twice changes
    nothing the second time. Scores are computed from skills, so a caller that
    keeps scores should recalculate them afterwards; ``changed`` holds the ids
    of the candidates whose skills moved, which is what to recalculate.
    """
    changes: Dict[str, Any] = {
        "changed": [], "profiles_changed": 0, "removed": 0, "added": 0,
        "refiled": 0, "levelled": 0, "left_alone": 0,
    }

    for candidate in session.execute(select(Candidate)).scalars().all():
        document = candidate.source_document
        payload = candidate.raw_extraction
        if document is None or not isinstance(payload, dict):
            changes["left_alone"] += 1
            continue
        try:
            extraction = CVExtraction.model_validate(payload)
        except ValidationError:
            changes["left_alone"] += 1
            continue

        rows, _ = _build_skill_rows(extraction, document.text_content)
        # Queried, not read off the relationship: sessions here keep their
        # objects after a commit, so the collection can still hold rows an
        # earlier pass deleted.
        stored = list(
            session.execute(select(Skill).where(Skill.candidate_id == candidate.id)).scalars()
        )
        if stored and not rows:
            # A reading that now yields nothing points at a parsing problem,
            # not at a candidate without a single skill.
            changes["left_alone"] += 1
            continue

        wanted = {row["name_normalized"]: row for row in rows}
        kept: set[str] = set()
        removed = added = refiled = levelled = 0

        for skill in stored:
            row = wanted.get(skill.name_normalized)
            if row is None or skill.name_normalized in kept:
                session.delete(skill)
                removed += 1
                continue
            kept.add(skill.name_normalized)
            if skill.category != row["category"]:
                skill.category = row["category"]
                refiled += 1
            # A language's level is derived too, so a row read before the level
            # was kept apart gets it now.
            if row.get("proficiency") and skill.proficiency != row["proficiency"]:
                skill.proficiency = row["proficiency"]
                levelled += 1

        for key, row in wanted.items():
            if key in kept:
                continue
            session.add(
                Skill(
                    candidate_id=candidate.id,
                    **{k: v for k, v in row.items() if k != "recognised"},
                )
            )
            added += 1

        if removed or added or refiled or levelled:
            changes["changed"].append(candidate.id)
            changes["profiles_changed"] += 1
            changes["removed"] += removed
            changes["added"] += added
            changes["refiled"] += refiled
            changes["levelled"] += levelled

    session.flush()
    return changes


def _persist_attributes(
    session: Session,
    candidate_id: int,
    extraction: CVExtraction,
    employment_rows: List[Dict[str, Any]],
) -> None:
    industries = list(extraction.professional.industries)
    for row in employment_rows:
        industry = row.get("industry")
        if industry and industry not in industries:
            industries.append(industry)

    groups = (
        ("industry", industries),
        ("strength", extraction.strengths),
        ("gap", extraction.potential_gaps),
        ("achievement", extraction.achievements),
    )
    for kind, values in groups:
        for index, value in enumerate(values[:40]):
            cleaned = strip_html(value)
            if not cleaned:
                continue
            session.add(
                CandidateAttribute(
                    candidate_id=candidate_id,
                    kind=kind,
                    value=cleaned[:2000],
                    value_normalized=cleaned.lower()[:200],
                    order_index=index,
                )
            )
