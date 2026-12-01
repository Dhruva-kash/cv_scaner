"""Deterministic ATS scoring engine (requirements 16, 17, 18, 19, 46).

No part of this module calls an LLM. Given the same candidate, job and weights
it always returns the same score, and every component records the inputs and
arithmetic that produced it so the recruiter can answer "why 87?".

Fairness (requirement 19): the engine reads only skills, experience, seniority,
education, industry and certifications. Name, location, age, gender and every
other protected or irrelevant characteristic are structurally absent from the
calculation, not merely discouraged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.core.config import ATSSettings, get_settings
from backend.services.normalization.education import rank_for_level
from backend.services.normalization.seniority import seniority_rank
from backend.services.normalization.skills import normalize_skill, skills_match

# Stored with every score, so a number on file says which rules produced it.
# 1.1 stopped awarding a dimension's full points when the job description asked
# nothing about it, and scales the dimensions the job did state to carry the
# whole hundred. Scores computed under 1.0 read higher and do not compare.
ENGINE_VERSION = "1.1"

# Fields the engine is permitted to read. Anything not listed cannot influence
# a score; the API asserts against this list.
SCORABLE_DIMENSIONS = (
    "skills",
    "experience",
    "seniority",
    "education",
    "industry",
    "certifications",
)


@dataclass
class CandidateFacts:
    """The only candidate data the scorer may see."""

    candidate_id: int
    skills: List[Tuple[str, str]] = field(default_factory=list)  # (name, category)
    total_experience_years: Optional[float] = None
    relevant_experience_years: Optional[float] = None
    seniority_level: Optional[str] = None
    education_rank: int = 0
    highest_qualification: Optional[str] = None
    industries: List[str] = field(default_factory=list)
    certifications: List[str] = field(default_factory=list)
    job_titles: List[str] = field(default_factory=list)

    @property
    def skill_names(self) -> List[str]:
        return [name for name, _ in self.skills]


@dataclass
class JobFacts:
    """The only job data the scorer may see."""

    job_id: int
    required_skills: List[str] = field(default_factory=list)
    preferred_skills: List[str] = field(default_factory=list)
    minimum_experience_years: float = 0.0
    maximum_experience_years: Optional[float] = None
    seniority: Optional[str] = None
    minimum_education_rank: int = 0
    education_requirements: List[str] = field(default_factory=list)
    industry_requirements: List[str] = field(default_factory=list)
    certifications: List[str] = field(default_factory=list)
    job_title: Optional[str] = None


@dataclass
class ComponentScore:
    """One dimension's result, with the numbers behind it."""

    name: str
    percentage: float           # 0-100, how well this dimension is met
    weight: float               # points this dimension contributes at 100%
    points: float               # percentage * weight / 100
    detail: Dict[str, Any] = field(default_factory=dict)
    explanation: str = ""
    # False when the job description asks nothing about this dimension. Such a
    # dimension used to award its full points to everyone, so a job naming only
    # skills and experience handed out forty of the hundred before a single CV
    # was read: a candidate with none of the required skills still reached the
    # sixties. It is left out of the score instead, and the dimensions the job
    # did state are scaled up to carry the whole hundred.
    applicable: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "percentage": round(self.percentage, 1),
            "weight": round(self.weight, 1),
            "points": round(self.points, 2),
            "explanation": self.explanation,
            "applicable": self.applicable,
            "detail": self.detail,
        }


@dataclass
class ScoreResult:
    overall: float
    components: Dict[str, ComponentScore]
    recommendation: str
    matched_requirements: List[Dict[str, Any]]
    missing_requirements: List[Dict[str, Any]]
    additional_strengths: List[str]
    weights: Dict[str, float]
    engine_version: str = ENGINE_VERSION

    def component_percentage(self, name: str) -> float:
        component = self.components.get(name)
        return round(component.percentage, 1) if component else 0.0

    def to_breakdown(self) -> Dict[str, Any]:
        """Full audit trail persisted alongside the score."""
        return {
            "engine_version": self.engine_version,
            "overall": round(self.overall, 1),
            "recommendation": self.recommendation,
            "weights": self.weights,
            "components": {name: c.to_dict() for name, c in self.components.items()},
            "arithmetic": [
                f"{c.name}: {c.percentage:.1f}% of {c.weight:.0f} points = {c.points:.2f}"
                for c in self.components.values()
            ],
            "total_points": round(sum(c.points for c in self.components.values()), 2),
            "fairness_note": (
                "Only skills, experience, seniority, education, industry and certifications "
                "were used. No protected or personal characteristic contributes to this score."
            ),
        }


# ---------------------------------------------------------------------------
# Skill matching
# ---------------------------------------------------------------------------

def _match_skill(requirement: str, candidate_skills: Sequence[str], threshold: int) -> Optional[str]:
    """Return the candidate skill satisfying ``requirement``, or ``None``."""
    canonical_req, _, _ = normalize_skill(requirement)
    if not canonical_req:
        return None
    for skill in candidate_skills:
        if skills_match(requirement, skill, threshold):
            return skill
    return None


def score_skills(
    candidate: CandidateFacts, job: JobFacts, settings: ATSSettings
) -> Tuple[ComponentScore, List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """Weighted coverage of required and preferred skills.

    Required skills carry full weight; preferred skills carry
    ``preferred_skill_credit`` of it. The percentage is earned credit over
    available credit, so a job with no listed skills does not penalise anyone.
    """
    threshold = settings.skill_fuzzy_threshold
    credit = settings.preferred_skill_credit
    candidate_skills = candidate.skill_names

    matched: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []
    earned = 0.0
    available = 0.0

    for requirement in job.required_skills:
        available += 1.0
        hit = _match_skill(requirement, candidate_skills, threshold)
        if hit:
            earned += 1.0
            matched.append({"type": "required_skill", "requirement": requirement, "evidence": hit, "weight": 1.0})
        else:
            missing.append({"type": "required_skill", "requirement": requirement, "weight": 1.0})

    for requirement in job.preferred_skills:
        available += credit
        hit = _match_skill(requirement, candidate_skills, threshold)
        if hit:
            earned += credit
            matched.append({"type": "preferred_skill", "requirement": requirement, "evidence": hit, "weight": credit})
        else:
            missing.append({"type": "preferred_skill", "requirement": requirement, "weight": credit})

    applicable = True
    if available <= 0:
        percentage = 100.0
        applicable = False
        explanation = (
            "The job description lists no specific skills, so this dimension is "
            "left out of the score and the others carry it."
        )
    else:
        percentage = min(100.0, (earned / available) * 100.0)
        required_hits = sum(1 for m in matched if m["type"] == "required_skill")
        explanation = (
            f"{required_hits} of {len(job.required_skills)} required skills matched"
            + (
                f", plus {sum(1 for m in matched if m['type'] == 'preferred_skill')} of "
                f"{len(job.preferred_skills)} preferred skills at {credit:g} credit each."
                if job.preferred_skills
                else "."
            )
        )

    # Skills the candidate has that the job did not ask for.
    requested = set(job.required_skills) | set(job.preferred_skills)
    extras: List[str] = []
    for skill in candidate_skills:
        if not any(skills_match(skill, r, threshold) for r in requested):
            extras.append(skill)

    component = ComponentScore(
        name="skills",
        percentage=percentage,
        weight=settings.weights.skills,
        points=percentage * settings.weights.skills / 100.0,
        applicable=applicable,
        detail={
            "required_total": len(job.required_skills),
            "required_matched": sum(1 for m in matched if m["type"] == "required_skill"),
            "preferred_total": len(job.preferred_skills),
            "preferred_matched": sum(1 for m in matched if m["type"] == "preferred_skill"),
            "credit_earned": round(earned, 2),
            "credit_available": round(available, 2),
            "preferred_credit_rate": credit,
            "candidate_skill_count": len(candidate_skills),
        },
        explanation=explanation,
    )
    return component, matched, missing, extras


# ---------------------------------------------------------------------------
# Experience
# ---------------------------------------------------------------------------

def score_experience(
    candidate: CandidateFacts, job: JobFacts, settings: ATSSettings
) -> Tuple[ComponentScore, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Score years of experience against the job's minimum.

    Meeting the minimum scores 100. Falling short scales linearly. Exceeding it
    is not rewarded further, and a candidate above a stated maximum is not
    penalised below 85: over-qualification is a hiring judgement, not a defect.
    """
    matched: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []

    # Prefer the recruiter-relevant figure when the CV supplied one.
    # "or" here read a genuine 0.0 - a candidate with no experience in the
    # field - as "not known" and quietly scored them on their total instead,
    # which is the one case where the difference decides the ranking.
    years = (
        candidate.relevant_experience_years
        if candidate.relevant_experience_years is not None
        else candidate.total_experience_years
    )
    minimum = job.minimum_experience_years or 0.0

    if years is None:
        component = ComponentScore(
            name="experience",
            percentage=0.0,
            weight=settings.weights.experience,
            points=0.0,
            detail={"candidate_years": None, "required_years": minimum, "reason": "no_experience_data"},
            explanation="No experience could be determined from the CV, so this dimension scores zero.",
            applicable=minimum > 0,
        )
        if minimum > 0:
            missing.append({"type": "experience", "requirement": f"{minimum:g}+ years of experience", "weight": 1.0})
        return component, matched, missing

    applicable = True
    if minimum <= 0:
        percentage = 100.0
        applicable = False
        explanation = (
            f"The job states no minimum experience, so this dimension is left out "
            f"of the score. The candidate has {years:g} years."
        )
    elif years >= minimum:
        percentage = 100.0
        explanation = f"{years:g} years meets the {minimum:g}-year minimum."
        matched.append(
            {"type": "experience", "requirement": f"{minimum:g}+ years of experience", "evidence": f"{years:g} years", "weight": 1.0}
        )
    else:
        percentage = max(0.0, (years / minimum) * 100.0)
        shortfall = minimum - years
        explanation = (
            f"{years:g} years against a {minimum:g}-year minimum, a shortfall of {shortfall:g} years "
            f"({percentage:.0f}% of the requirement)."
        )
        missing.append(
            {
                "type": "experience",
                "requirement": f"{minimum:g}+ years of experience",
                "detail": f"CV evidences {years:g} years",
                "weight": 1.0,
            }
        )

    over_maximum = False
    if job.maximum_experience_years and years > job.maximum_experience_years:
        over_maximum = True
        percentage = min(percentage, 85.0)
        explanation += (
            f" The job indicates an upper range of {job.maximum_experience_years:g} years; "
            "the candidate is above it, which the recruiter should weigh directly."
        )

    component = ComponentScore(
        name="experience",
        percentage=percentage,
        weight=settings.weights.experience,
        points=percentage * settings.weights.experience / 100.0,
        applicable=applicable,
        detail={
            "candidate_years": years,
            "candidate_total_years": candidate.total_experience_years,
            "candidate_relevant_years": candidate.relevant_experience_years,
            "required_years": minimum,
            "maximum_years": job.maximum_experience_years,
            "over_maximum": over_maximum,
        },
        explanation=explanation,
    )
    return component, matched, missing


# ---------------------------------------------------------------------------
# Seniority
# ---------------------------------------------------------------------------

def score_seniority(
    candidate: CandidateFacts, job: JobFacts, settings: ATSSettings
) -> Tuple[ComponentScore, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compare the candidate's level against the level the job is pitched at.

    One level either side still scores well; the gap widens the penalty.
    """
    matched: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []

    required_rank = seniority_rank(job.seniority)
    candidate_rank = seniority_rank(candidate.seniority_level)

    if required_rank == 0:
        component = ComponentScore(
            name="seniority",
            percentage=100.0,
            weight=settings.weights.seniority,
            points=settings.weights.seniority,
            applicable=False,
            detail={"job_seniority": job.seniority, "candidate_seniority": candidate.seniority_level, "reason": "no_requirement"},
            explanation="The job description does not state a seniority level, so no candidate is penalised here.",
        )
        return component, matched, missing

    if candidate_rank == 0:
        component = ComponentScore(
            name="seniority",
            percentage=50.0,
            weight=settings.weights.seniority,
            points=settings.weights.seniority * 0.5,
            detail={"job_seniority": job.seniority, "candidate_seniority": None, "reason": "candidate_level_unknown"},
            explanation=(
                f"The job is pitched at {job.seniority} level, but no seniority could be read from the "
                "candidate's job titles. Scored at the midpoint rather than assumed."
            ),
        )
        return component, matched, missing

    gap = candidate_rank - required_rank
    if gap == 0:
        percentage = 100.0
        explanation = f"Candidate level ({candidate.seniority_level}) matches the {job.seniority} requirement."
        matched.append({"type": "seniority", "requirement": f"{job.seniority} level", "evidence": candidate.seniority_level, "weight": 1.0})
    elif gap > 0:
        # Above the asked-for level: still a strong fit, tapered slightly.
        percentage = max(75.0, 100.0 - (gap * 8.0))
        explanation = (
            f"Candidate level ({candidate.seniority_level}) is {gap} step(s) above the {job.seniority} requirement."
        )
        matched.append({"type": "seniority", "requirement": f"{job.seniority} level", "evidence": candidate.seniority_level, "weight": 1.0})
    else:
        shortfall = abs(gap)
        percentage = max(0.0, 100.0 - (shortfall * 30.0))
        explanation = (
            f"Candidate level ({candidate.seniority_level}) is {shortfall} step(s) below the {job.seniority} requirement."
        )
        missing.append(
            {"type": "seniority", "requirement": f"{job.seniority} level", "detail": f"CV evidences {candidate.seniority_level}", "weight": 1.0}
        )

    component = ComponentScore(
        name="seniority",
        percentage=percentage,
        weight=settings.weights.seniority,
        points=percentage * settings.weights.seniority / 100.0,
        detail={
            "job_seniority": job.seniority,
            "job_rank": required_rank,
            "candidate_seniority": candidate.seniority_level,
            "candidate_rank": candidate_rank,
            "gap": gap,
        },
        explanation=explanation,
    )
    return component, matched, missing


# ---------------------------------------------------------------------------
# Education
# ---------------------------------------------------------------------------

def score_education(
    candidate: CandidateFacts, job: JobFacts, settings: ATSSettings
) -> Tuple[ComponentScore, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compare highest qualification rank against the job's minimum."""
    matched: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []

    required = job.minimum_education_rank
    if required <= 0:
        for requirement in job.education_requirements:
            required = max(required, rank_for_level_from_text(requirement))

    if required <= 0:
        component = ComponentScore(
            name="education",
            percentage=100.0,
            weight=settings.weights.education,
            points=settings.weights.education,
            applicable=False,
            detail={"required_rank": 0, "candidate_rank": candidate.education_rank, "reason": "no_requirement"},
            explanation="The job description states no qualification requirement.",
        )
        return component, matched, missing

    requirement_label = job.education_requirements[0] if job.education_requirements else f"qualification level {required}"

    if candidate.education_rank <= 0:
        component = ComponentScore(
            name="education",
            percentage=0.0,
            weight=settings.weights.education,
            points=0.0,
            detail={"required_rank": required, "candidate_rank": 0, "reason": "no_education_found"},
            explanation="No recognised qualification was found on the CV.",
        )
        missing.append({"type": "education", "requirement": requirement_label, "weight": 1.0})
        return component, matched, missing

    if candidate.education_rank >= required:
        percentage = 100.0
        explanation = f"{candidate.highest_qualification} meets the requirement ({requirement_label})."
        matched.append(
            {"type": "education", "requirement": requirement_label, "evidence": candidate.highest_qualification, "weight": 1.0}
        )
    else:
        # One level below still carries most of the credit.
        shortfall = required - candidate.education_rank
        percentage = max(0.0, 100.0 - (shortfall * 35.0))
        explanation = (
            f"{candidate.highest_qualification} is {shortfall} level(s) below the requirement ({requirement_label})."
        )
        missing.append(
            {"type": "education", "requirement": requirement_label, "detail": f"CV evidences {candidate.highest_qualification}", "weight": 1.0}
        )

    component = ComponentScore(
        name="education",
        percentage=percentage,
        weight=settings.weights.education,
        points=percentage * settings.weights.education / 100.0,
        detail={
            "required_rank": required,
            "candidate_rank": candidate.education_rank,
            "candidate_qualification": candidate.highest_qualification,
            "requirement_text": requirement_label,
        },
        explanation=explanation,
    )
    return component, matched, missing


def rank_for_level_from_text(text: str) -> int:
    from backend.services.normalization.education import parse_requirement_level

    return parse_requirement_level(text)


# ---------------------------------------------------------------------------
# Industry
# ---------------------------------------------------------------------------

def score_industry(
    candidate: CandidateFacts, job: JobFacts, settings: ATSSettings
) -> Tuple[ComponentScore, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Proportion of the job's industry requirements the candidate evidences."""
    matched: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []

    requirements = [r for r in job.industry_requirements if r.strip()]
    if not requirements:
        component = ComponentScore(
            name="industry",
            percentage=100.0,
            weight=settings.weights.industry,
            points=settings.weights.industry,
            applicable=False,
            detail={"required": [], "candidate": candidate.industries, "reason": "no_requirement"},
            explanation="The job description names no industry requirement.",
        )
        return component, matched, missing

    haystack = [i.lower() for i in candidate.industries]
    hits = 0
    for requirement in requirements:
        needle = requirement.lower().strip()
        evidence = next(
            (i for i in haystack if needle in i or i in needle or skills_match(requirement, i, 90)),
            None,
        )
        if evidence:
            hits += 1
            matched.append({"type": "industry", "requirement": requirement, "evidence": evidence, "weight": 1.0})
        else:
            missing.append({"type": "industry", "requirement": requirement, "weight": 1.0})

    percentage = (hits / len(requirements)) * 100.0
    component = ComponentScore(
        name="industry",
        percentage=percentage,
        weight=settings.weights.industry,
        points=percentage * settings.weights.industry / 100.0,
        detail={"required": requirements, "candidate": candidate.industries, "matched_count": hits},
        explanation=f"{hits} of {len(requirements)} industry requirement(s) evidenced on the CV.",
    )
    return component, matched, missing


# ---------------------------------------------------------------------------
# Certifications
# ---------------------------------------------------------------------------

def score_certifications(
    candidate: CandidateFacts, job: JobFacts, settings: ATSSettings
) -> Tuple[ComponentScore, List[Dict[str, Any]], List[Dict[str, Any]]]:
    matched: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []

    requirements = [c for c in job.certifications if c.strip()]
    if not requirements:
        component = ComponentScore(
            name="certifications",
            percentage=100.0,
            weight=settings.weights.certifications,
            points=settings.weights.certifications,
            applicable=False,
            detail={"required": [], "candidate": candidate.certifications, "reason": "no_requirement"},
            explanation="The job description requires no certification.",
        )
        return component, matched, missing

    held = [c.lower() for c in candidate.certifications]
    hits = 0
    for requirement in requirements:
        needle = requirement.lower().strip()
        evidence = next(
            (c for c in held if needle in c or _significant_overlap(needle, c)),
            None,
        )
        if evidence:
            hits += 1
            matched.append({"type": "certification", "requirement": requirement, "evidence": evidence, "weight": 1.0})
        else:
            missing.append({"type": "certification", "requirement": requirement, "weight": 1.0})

    percentage = (hits / len(requirements)) * 100.0
    component = ComponentScore(
        name="certifications",
        percentage=percentage,
        weight=settings.weights.certifications,
        points=percentage * settings.weights.certifications / 100.0,
        detail={"required": requirements, "candidate": candidate.certifications, "matched_count": hits},
        explanation=f"{hits} of {len(requirements)} required certification(s) found on the CV.",
    )
    return component, matched, missing


def _significant_overlap(a: str, b: str) -> bool:
    """True when two certification names share most of their meaningful words."""
    stop = {"certified", "certificate", "certification", "professional", "associate", "the", "of", "in", "and"}
    words_a = {w for w in a.split() if len(w) > 2 and w not in stop}
    words_b = {w for w in b.split() if len(w) > 2 and w not in stop}
    if not words_a or not words_b:
        return False
    overlap = len(words_a & words_b)
    return overlap >= 2 or overlap == min(len(words_a), len(words_b))


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def recommendation_for(score: float, settings: ATSSettings) -> str:
    thresholds = settings.thresholds
    if score >= thresholds.strong_match:
        return "Strong Match"
    if score >= thresholds.recommended:
        return "Recommended"
    if score >= thresholds.consider:
        return "Consider"
    return "Low Match"


def score_candidate(
    candidate: CandidateFacts, job: JobFacts, settings: Optional[ATSSettings] = None
) -> ScoreResult:
    """Produce the full explainable score for one candidate against one job."""
    settings = settings or get_settings().ats

    weights = settings.weights.as_dict()
    total_weight = sum(weights.values())
    # Renormalise so the score is always out of 100 even if the recruiter's
    # weights do not add up.
    if total_weight > 0 and abs(total_weight - 100.0) > 0.01:
        scale = 100.0 / total_weight
        normalised = {k: v * scale for k, v in weights.items()}
        settings = settings.model_copy(update={"weights": settings.weights.model_copy(update=normalised)})
        weights = settings.weights.as_dict()

    matched: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []

    skills_component, skill_matched, skill_missing, extras = score_skills(candidate, job, settings)
    matched.extend(skill_matched)
    missing.extend(skill_missing)

    components: Dict[str, ComponentScore] = {"skills": skills_component}

    for scorer, key in (
        (score_experience, "experience"),
        (score_seniority, "seniority"),
        (score_education, "education"),
        (score_industry, "industry"),
        (score_certifications, "certifications"),
    ):
        component, component_matched, component_missing = scorer(candidate, job, settings)
        components[key] = component
        matched.extend(component_matched)
        missing.extend(component_missing)

    # Only the dimensions the job actually stated take part. Their weights are
    # scaled up to total a hundred, so the score answers "how well does this CV
    # meet what the job asked for" rather than crediting silence.
    stated = [key for key, component in components.items() if component.applicable]
    stated_weight = sum(weights[key] for key in stated)
    if stated_weight > 0:
        scale = 100.0 / stated_weight
        for key, component in components.items():
            if component.applicable:
                component.weight = weights[key] * scale
                component.points = component.percentage * component.weight / 100.0
            else:
                component.weight = 0.0
                component.points = 0.0
        weights = {key: components[key].weight for key in components}
    else:
        # A job description stating no requirement at all cannot rank anyone.
        # Everyone used to score a hundred here, which reads as a strong match
        # for every candidate on file.
        for component in components.values():
            component.weight = 0.0
            component.points = 0.0
        weights = {key: 0.0 for key in components}

    overall = round(sum(c.points for c in components.values()), 1)
    overall = max(0.0, min(100.0, overall))

    return ScoreResult(
        overall=overall,
        components=components,
        recommendation=recommendation_for(overall, settings),
        matched_requirements=matched,
        missing_requirements=missing,
        additional_strengths=extras[:40],
        weights={k: round(v, 2) for k, v in weights.items()},
    )
