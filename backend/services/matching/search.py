"""Candidate querying: structured filters, ranking and natural-language search.

The LLM only ever translates a phrase into a filter object (requirement 23). It
never sees candidate rows and never decides who matches; every filter below is
executed as SQL against SQLite.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import Select, and_, distinct, func, or_, select
from sqlalchemy.orm import Session, selectinload

from backend.core.logging_config import get_logger
from backend.models.entities import (
    Candidate,
    CandidateAttribute,
    CandidateScore,
    Certification,
    Education,
    Employment,
    JobDescription,
    Skill,
    SourceDocument,
)
from backend.schemas.jd import SearchFilters
from backend.services.normalization.education import (
    EDUCATION_RANKS,
    normalize_degree,
    top_education,
)
from backend.services.normalization.skills import normalize_skill

logger = get_logger(__name__)

SORTABLE_COLUMNS: Dict[str, Any] = {
    "name": Candidate.name,
    "candidate_code": Candidate.candidate_code,
    "current_job_title": Candidate.current_job_title,
    "current_company": Candidate.current_company,
    "location": Candidate.location,
    "total_experience_years": Candidate.total_experience_years,
    "relevant_experience_years": Candidate.relevant_experience_years,
    "highest_qualification": Candidate.education_rank,
    "graduation_year": Candidate.graduation_year,
    "status": Candidate.status,
    "created_at": Candidate.created_at,
    "score": CandidateScore.overall_score,
    "skills_score": CandidateScore.skills_score,
    "experience_score": CandidateScore.experience_score,
    "recommendation": CandidateScore.overall_score,
}


def _apply_skill_filter(
    statement: Select, skills: Sequence[str], match_all: bool
) -> Select:
    """Filter on canonical skill names.

    ``match_all`` uses one EXISTS per skill so a candidate must hold every one;
    otherwise a single IN clause is enough.
    """
    canonical = [normalize_skill(s)[0].lower() for s in skills if s.strip()]
    canonical = [c for c in canonical if c]
    if not canonical:
        return statement

    if match_all:
        for name in canonical:
            statement = statement.where(
                select(Skill.id)
                .where(Skill.candidate_id == Candidate.id, Skill.name_normalized == name)
                .exists()
            )
        return statement

    return statement.where(
        select(Skill.id)
        .where(Skill.candidate_id == Candidate.id, Skill.name_normalized.in_(canonical))
        .exists()
    )


def _contains(column, value: str):
    """Case-insensitive "contains", with the searcher's own wildcards disarmed.

    SQL LIKE reads ``%`` and ``_`` as wildcards, so a recruiter searching for
    "100%" used to match every candidate and "C_" matched a C followed by
    anything. ``autoescape`` escapes those two characters in the value, and the
    escape character itself, which leaves the wildcards this function adds as
    the only two in the pattern.
    """
    return column.icontains(value, autoescape=True)


def _any_like(column, values: Sequence[str]):
    """OR of case-insensitive contains clauses."""
    clauses = [_contains(column, v.strip()) for v in values if v and v.strip()]
    return or_(*clauses) if clauses else None


# ---------------------------------------------------------------------------
# Free text
# ---------------------------------------------------------------------------

# Words that describe how a request was phrased rather than what to look for.
# Kept deliberately short: every term that survives has to be found in the CV,
# so pruning too eagerly loses people. Nothing here is a skill, a place or a
# job title - note the absence of "go", "lead", "senior" and "us".
_SEARCH_STOPWORDS = frozenset("""
a about an and any are around as at be been being both but by can could did do
does doing for from had has have having he her him his how if in into is it
its like me more most my near of on once only or our out over own she should so
some such than that the their them then there these they this those to too
under was we were what when where which who whom whose why will with within
without would you your
anybody anyone applicant applicants candidate candidates curriculum cv cvs
exp experience find get give job jobs list looking need needs people person
position positions profile profiles resume resumes role roles search see show
somebody someone something vitae want wanted work worked working year years yrs
available based ideal ideally least living located max maximum min minimum must
preferably
""".split())

# Holds "C++", "C#", "node.js", "CI/CD" and "front-end" together while dropping
# the punctuation around "London," or "(remote)".
_TERM_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9+#./_&-]*[A-Za-z0-9+#])?")
_PHRASE_RE = re.compile(r'"([^"]+)"')
_MAX_KEYWORDS = 12


def _is_useful_term(term: str) -> bool:
    """Would this word narrow a substring search, or only add noise?"""
    if term.lower() in _SEARCH_STOPWORDS:
        return False
    # "go", "it" and "ai" are inside "Google", "with" and "available". As a
    # substring they cost more than they find. "C#" and "R&D" do not.
    if len(term) < 3 and term.isalnum():
        return False
    # A quantity left over from "5+ years", but not a standard's number such as
    # the 9001 in ISO 9001.
    digits = term.rstrip("+")
    if digits.isdigit() and len(digits) < 4:
        return False
    return True


def keywords_from_query(query: Optional[str]) -> List[str]:
    """Split a typed phrase into the terms worth searching for.

    The whole phrase used to be searched as one string, so "senior python
    developer" found only a CV carrying those three words in that order, and
    the natural-language fallback therefore returned nothing almost every time.
    Each term is now searched separately and a candidate has to match them all.

    A "quoted phrase" is kept whole, since that is how to ask for one.
    """
    if not query or not query.strip():
        return []

    phrases = [phrase.strip() for phrase in _PHRASE_RE.findall(query)]
    remainder = _PHRASE_RE.sub(" ", query)
    terms = [t for t in _TERM_RE.findall(remainder) if _is_useful_term(t)]

    out: List[str] = []
    seen = set()
    for term in [p for p in phrases if p] + terms:
        if term.lower() not in seen:
            seen.add(term.lower())
            out.append(term)
        if len(out) >= _MAX_KEYWORDS:
            break

    # It was all filler. Search the phrase itself rather than return no filter
    # at all, which would list every candidate as a match.
    return out or [query.strip()]


def _merge_keywords(keywords: Sequence[str], query: Optional[str]) -> List[str]:
    """The explicit keyword list plus the terms of a typed phrase, once each.

    An entry in ``keywords`` stays whole: the model answers with phrases like
    "project management", and splitting those would widen the search rather
    than narrow it.
    """
    out: List[str] = []
    seen = set()
    for term in [k.strip() for k in keywords] + keywords_from_query(query):
        if term and term.lower() not in seen:
            seen.add(term.lower())
            out.append(term)
    return out[:_MAX_KEYWORDS]


def _keyword_clause(term: str):
    """One free-text term, across the fields a recruiter would scan by eye.

    The stored CV text is included, so a term buried in a bullet is findable.
    """
    return or_(
        _contains(Candidate.name, term),
        _contains(Candidate.current_job_title, term),
        _contains(Candidate.current_company, term),
        _contains(Candidate.professional_summary, term),
        _contains(Candidate.ai_summary, term),
        _contains(Candidate.location, term),
        select(Skill.id)
        .where(Skill.candidate_id == Candidate.id, _contains(Skill.name, term))
        .exists(),
        select(Employment.id)
        .where(
            Employment.candidate_id == Candidate.id,
            or_(
                _contains(Employment.company, term),
                _contains(Employment.job_title, term),
            ),
        )
        .exists(),
        select(SourceDocument.id)
        .where(
            SourceDocument.id == Candidate.source_document_id,
            _contains(SourceDocument.text_content, term),
        )
        .exists(),
    )


def build_query(
    session: Session,
    filters: SearchFilters,
    *,
    job_id: Optional[int] = None,
    include_failed: bool = False,
) -> Select:
    """Compose the SELECT for the candidate table.

    Left-joins the score for ``job_id`` so unscored candidates still appear.
    """
    statement = select(Candidate)

    if job_id is not None:
        statement = statement.outerjoin(
            CandidateScore,
            and_(CandidateScore.candidate_id == Candidate.id, CandidateScore.job_id == job_id),
        )
    else:
        # No job selected: join nothing, so score columns read as null.
        statement = statement.outerjoin(
            CandidateScore, CandidateScore.candidate_id == Candidate.id
        ).where(CandidateScore.id.is_(None))

    if not include_failed:
        statement = statement.where(Candidate.processing_status == "success")

    statement = _apply_skill_filter(statement, filters.skills, filters.skills_match_all)

    if filters.minimum_experience is not None:
        statement = statement.where(Candidate.total_experience_years >= filters.minimum_experience)
    if filters.maximum_experience is not None:
        statement = statement.where(Candidate.total_experience_years <= filters.maximum_experience)
    if filters.minimum_relevant_experience is not None:
        statement = statement.where(
            Candidate.relevant_experience_years >= filters.minimum_relevant_experience
        )

    if filters.education_levels:
        ranks = [EDUCATION_RANKS.get(level, 0) for level in filters.education_levels]
        ranks = [r for r in ranks if r > 0]
        exact = [level for level in filters.education_levels if level in EDUCATION_RANKS]
        clauses = []
        if exact:
            clauses.append(Candidate.highest_qualification.in_(exact))
        if ranks:
            # "Masters" should also surface a Doctorate holder.
            clauses.append(Candidate.education_rank >= min(ranks))
        if clauses:
            statement = statement.where(or_(*clauses))

    if filters.degrees:
        normalised = [normalize_degree(d)[1] for d in filters.degrees]
        clauses = [
            select(Education.id)
            .where(
                Education.candidate_id == Candidate.id,
                or_(
                    *[_contains(Education.degree, d) for d in filters.degrees],
                    *[_contains(Education.degree_normalized, d) for d in normalised if d],
                ),
            )
            .exists()
        ]
        statement = statement.where(or_(*clauses))

    if filters.institutions:
        statement = statement.where(
            select(Education.id)
            .where(
                Education.candidate_id == Candidate.id,
                _any_like(Education.institution, filters.institutions),
            )
            .exists()
        )

    if filters.locations:
        clause = _any_like(Candidate.location, filters.locations)
        if clause is not None:
            statement = statement.where(clause)

    if filters.companies:
        statement = statement.where(
            or_(
                _any_like(Candidate.current_company, filters.companies),
                select(Employment.id)
                .where(
                    Employment.candidate_id == Candidate.id,
                    _any_like(Employment.company, filters.companies),
                )
                .exists(),
            )
        )

    if filters.job_titles:
        statement = statement.where(
            or_(
                _any_like(Candidate.current_job_title, filters.job_titles),
                select(Employment.id)
                .where(
                    Employment.candidate_id == Candidate.id,
                    _any_like(Employment.job_title, filters.job_titles),
                )
                .exists(),
            )
        )

    if filters.industries:
        statement = statement.where(
            select(CandidateAttribute.id)
            .where(
                CandidateAttribute.candidate_id == Candidate.id,
                CandidateAttribute.kind == "industry",
                _any_like(CandidateAttribute.value, filters.industries),
            )
            .exists()
        )

    if filters.certifications:
        statement = statement.where(
            select(Certification.id)
            .where(
                Certification.candidate_id == Candidate.id,
                _any_like(Certification.name, filters.certifications),
            )
            .exists()
        )

    if filters.statuses:
        statement = statement.where(Candidate.status.in_(filters.statuses))
    if filters.shortlisted_only:
        statement = statement.where(Candidate.is_shortlisted.is_(True))

    if job_id is not None:
        if filters.minimum_score is not None:
            statement = statement.where(CandidateScore.overall_score >= filters.minimum_score)
        if filters.maximum_score is not None:
            statement = statement.where(CandidateScore.overall_score <= filters.maximum_score)
        if filters.recommendations:
            statement = statement.where(CandidateScore.recommendation.in_(filters.recommendations))

    # Free text: the keyword list as given, and a typed phrase term by term. A
    # candidate has to match every one of them.
    for term in _merge_keywords(filters.keywords, filters.keyword_query):
        statement = statement.where(_keyword_clause(term))

    return statement


def search_candidates(
    session: Session,
    filters: SearchFilters,
    *,
    job_id: Optional[int] = None,
    sort_by: str = "score",
    sort_desc: bool = True,
    page: int = 1,
    page_size: int = 50,
    include_failed: bool = False,
) -> Dict[str, Any]:
    """Run the filter and return one page of ranked candidates."""
    statement = build_query(session, filters, job_id=job_id, include_failed=include_failed)

    total = session.execute(
        select(func.count()).select_from(statement.subquery())
    ).scalar() or 0

    column = SORTABLE_COLUMNS.get(sort_by)
    if column is None or (job_id is None and sort_by in {"score", "skills_score", "experience_score", "recommendation"}):
        column = Candidate.name
        sort_desc = False

    order = column.desc() if sort_desc else column.asc()
    # Null scores sort last on a descending score sort rather than first.
    statement = statement.order_by(order.nullslast(), Candidate.id.asc())

    page = max(1, page)
    page_size = max(1, min(500, page_size))
    statement = statement.offset((page - 1) * page_size).limit(page_size)
    statement = statement.options(
        selectinload(Candidate.skills),
        selectinload(Candidate.scores),
        selectinload(Candidate.source_document),
        selectinload(Candidate.education),
    )

    candidates = list(session.execute(statement).scalars().unique().all())
    rank_offset = (page - 1) * page_size

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
        "sort_by": sort_by,
        "sort_desc": sort_desc,
        "job_id": job_id,
        "candidates": [
            candidate_row(c, job_id, rank_offset + index + 1) for index, c in enumerate(candidates)
        ],
    }


def _score_for(candidate: Candidate, job_id: Optional[int]) -> Optional[CandidateScore]:
    if job_id is None:
        return None
    for score in candidate.scores:
        if score.job_id == job_id:
            return score
    return None


def candidate_row(candidate: Candidate, job_id: Optional[int], rank: int) -> Dict[str, Any]:
    """One row of the recruiter table (requirement 21)."""
    score = _score_for(candidate, job_id)
    top_skills = [s.name for s in sorted(candidate.skills, key=lambda s: (s.category, s.name))][:8]

    return {
        "rank": rank,
        "id": candidate.id,
        "candidate_code": candidate.candidate_code,
        "name": candidate.name or "Name not found",
        "email": candidate.email,
        "phone": candidate.phone,
        "linkedin": candidate.linkedin,
        "current_job_title": candidate.current_job_title,
        "current_company": candidate.current_company,
        "location": candidate.location,
        "total_experience_years": candidate.total_experience_years,
        "relevant_experience_years": candidate.relevant_experience_years,
        "seniority_level": candidate.seniority_level,
        "highest_qualification": candidate.highest_qualification,
        "highest_degree": candidate.highest_degree,
        "highest_institution": candidate.highest_institution,
        "graduation_year": candidate.graduation_year,
        # The two strongest qualifications, so the table shows a Masters and the
        # Bachelors beneath it rather than one line.
        "top_education": top_education(candidate.education, limit=2),
        "position_applied": candidate.position_applied,
        "company_applied_to": candidate.company_applied_to,
        "has_cover_letter": candidate.cover_letter_document_id is not None,
        "summary": candidate.ai_summary or candidate.professional_summary,
        "top_skills": top_skills,
        "skill_count": len(candidate.skills),
        "ats_score": round(score.overall_score, 1) if score else None,
        "skills_score": round(score.skills_score, 1) if score else None,
        "experience_score": round(score.experience_score, 1) if score else None,
        "recommendation": score.recommendation if score else None,
        "matched_count": len(score.matched_requirements or []) if score else 0,
        "missing_count": len(score.missing_requirements or []) if score else 0,
        "status": candidate.status,
        "is_shortlisted": candidate.is_shortlisted,
        "processing_status": candidate.processing_status,
        "cv_filename": candidate.source_document.filename if candidate.source_document else None,
        "created_at": candidate.created_at.isoformat() if candidate.created_at else None,
    }


# ---------------------------------------------------------------------------
# Natural-language search
# ---------------------------------------------------------------------------

def natural_language_filters(query: str) -> Tuple[SearchFilters, Dict[str, Any]]:
    """Translate a recruiter's phrase into structured filters via the LLM."""
    from backend.prompts.nl_search import build_messages
    from backend.schemas.jd import SEARCH_JSON_SCHEMA
    from backend.services.llm.base import LLMError
    from backend.services.llm.factory import structured_call

    try:
        result = structured_call(
            build_messages(query),
            SearchFilters,
            SEARCH_JSON_SCHEMA,
            schema_name="search_filters",
            temperature=0.0,
            max_tokens=600,
        )
    except LLMError as exc:
        logger.info("Natural-language search fell back to keywords: %s", exc)
        # Without the model the query still works, as a term-by-term search.
        return SearchFilters(keyword_query=query), {
            "translated": False,
            "reason": str(exc),
            "fallback": "keyword search",
            "terms": keywords_from_query(query),
        }

    filters: SearchFilters = result.data
    if filters.is_empty():
        filters = SearchFilters(keyword_query=query)
        return filters, {
            "translated": False,
            "reason": "The model produced no usable filters.",
            "fallback": "keyword search",
            "terms": keywords_from_query(query),
        }

    return filters, {
        "translated": True,
        "model": result.model,
        "attempts": result.attempts,
        "duration_ms": result.duration_ms,
    }


# ---------------------------------------------------------------------------
# Filter option lists for the UI
# ---------------------------------------------------------------------------

def filter_options(session: Session, limit: int = 200) -> Dict[str, Any]:
    """Distinct values for the filter panel, most frequent first."""

    def top(column, model=None, extra_where=None) -> List[Dict[str, Any]]:
        source = model or Candidate
        statement = select(column, func.count(distinct(source.candidate_id if model else Candidate.id)))
        if extra_where is not None:
            statement = statement.where(extra_where)
        statement = (
            statement.where(column.isnot(None), column != "")
            .group_by(column)
            .order_by(func.count(distinct(source.candidate_id if model else Candidate.id)).desc())
            .limit(limit)
        )
        return [{"value": value, "count": count} for value, count in session.execute(statement)]

    return {
        "skills": top(Skill.name, Skill),
        "locations": top(Candidate.location),
        "companies": top(Candidate.current_company),
        "job_titles": top(Candidate.current_job_title),
        "qualifications": top(Candidate.highest_qualification),
        "institutions": top(Education.institution, Education),
        "certifications": top(Certification.name, Certification),
        "industries": top(
            CandidateAttribute.value, CandidateAttribute, CandidateAttribute.kind == "industry"
        ),
        "statuses": [
            {"value": value, "count": count}
            for value, count in session.execute(
                select(Candidate.status, func.count(Candidate.id)).group_by(Candidate.status)
            )
        ],
        "recommendations": [
            {"value": value, "count": count}
            for value, count in session.execute(
                select(CandidateScore.recommendation, func.count(CandidateScore.id))
                .group_by(CandidateScore.recommendation)
            )
            if value
        ],
        "jobs": [
            {"id": job.id, "name": job.name, "is_active": job.is_active}
            for job in session.execute(select(JobDescription).order_by(JobDescription.id.desc())).scalars()
        ],
    }
