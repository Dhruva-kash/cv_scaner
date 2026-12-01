"""Job description extraction contract and natural-language search filter contract."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import Field, field_validator

from backend.schemas.cv import LenientModel, clean_str, clean_str_list


class JDExtraction(LenientModel):
    """Structured requirements pulled out of a pasted or uploaded job description."""

    job_title: Optional[str] = None
    seniority: Optional[str] = None
    required_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    minimum_experience_years: float = 0.0
    maximum_experience_years: Optional[float] = None
    education_requirements: List[str] = Field(default_factory=list)
    certifications: List[str] = Field(default_factory=list)
    industry_requirements: List[str] = Field(default_factory=list)
    responsibilities: List[str] = Field(default_factory=list)
    location: Optional[str] = None
    employment_type: Optional[str] = None

    @field_validator("job_title", "seniority", "location", "employment_type", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator(
        "required_skills", "preferred_skills", "education_requirements",
        "certifications", "industry_requirements", "responsibilities", mode="before",
    )
    @classmethod
    def _clean_list(cls, v: Any) -> Any:
        return clean_str_list(v)

    @field_validator("minimum_experience_years", mode="before")
    @classmethod
    def _parse_min(cls, v: Any) -> float:
        years = _parse_years(v)
        return years if years is not None else 0.0

    @field_validator("maximum_experience_years", mode="before")
    @classmethod
    def _parse_max(cls, v: Any) -> Optional[float]:
        return _parse_years(v)

    @field_validator("seniority")
    @classmethod
    def _normalise_seniority(cls, v: Optional[str]) -> Optional[str]:
        if not v:
            return None
        lowered = v.lower()
        for level, patterns in _SENIORITY_PATTERNS:
            if any(p in lowered for p in patterns):
                return level
        return v


def _parse_years(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        years = float(v)
    else:
        text = clean_str(v)
        if not text:
            return None
        match = re.search(r"(\d+(?:\.\d+)?)", text.replace(",", "."))
        if not match:
            return None
        years = float(match.group(1))
    return round(years, 2) if 0 <= years <= 60 else None


_SENIORITY_PATTERNS: List[tuple[str, tuple[str, ...]]] = [
    ("Executive", ("chief", "cxo", "ceo", "cto", "cfo", "vp ", "vice president", "president")),
    ("Director", ("director", "head of")),
    ("Manager", ("manager", "management", "team lead", "team leader")),
    ("Lead", ("lead", "principal", "staff engineer", "architect")),
    ("Senior", ("senior", "sr.", "sr ")),
    ("Mid", ("mid", "intermediate", "associate", "experienced")),
    ("Junior", ("junior", "jr.", "jr ", "entry", "graduate", "trainee", "intern", "fresher")),
]


class CoverLetterExtraction(LenientModel):
    """What the model reads out of a cover letter."""

    position_applied: Optional[str] = None
    company_applied_to: Optional[str] = None
    summary: Optional[str] = None
    key_points: List[str] = Field(default_factory=list)

    @field_validator("position_applied", "company_applied_to", "summary", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator("key_points", mode="before")
    @classmethod
    def _clean_list(cls, v: Any) -> Any:
        return clean_str_list(v)

    @field_validator("position_applied")
    @classmethod
    def _sane_title(cls, v: Optional[str]) -> Optional[str]:
        """Reject a whole sentence returned in place of a job title."""
        if not v:
            return None
        if len(v) > 90 or len(v.split()) > 10:
            return None
        return v


class SearchFilters(LenientModel):
    """Structured filters produced from a recruiter's natural-language query.

    Only job-relevant dimensions exist here. There is deliberately no field for a
    protected characteristic, so a query about one cannot become a filter.
    """

    skills: List[str] = Field(default_factory=list)
    skills_match_all: bool = True
    minimum_experience: Optional[float] = None
    maximum_experience: Optional[float] = None
    minimum_relevant_experience: Optional[float] = None
    education_levels: List[str] = Field(default_factory=list)
    degrees: List[str] = Field(default_factory=list)
    institutions: List[str] = Field(default_factory=list)
    locations: List[str] = Field(default_factory=list)
    companies: List[str] = Field(default_factory=list)
    job_titles: List[str] = Field(default_factory=list)
    industries: List[str] = Field(default_factory=list)
    certifications: List[str] = Field(default_factory=list)
    minimum_score: Optional[float] = None
    maximum_score: Optional[float] = None
    recommendations: List[str] = Field(default_factory=list)
    statuses: List[str] = Field(default_factory=list)
    shortlisted_only: bool = False
    keywords: List[str] = Field(default_factory=list)
    # A phrase typed into the search box, split into terms when the query runs.
    # Separate from ``keywords`` because an entry there is an exact phrase,
    # whereas this is a sentence whose words have to be found individually.
    keyword_query: Optional[str] = None

    @field_validator(
        "skills", "education_levels", "degrees", "institutions", "locations", "companies",
        "job_titles", "industries", "certifications", "recommendations", "statuses",
        "keywords", mode="before",
    )
    @classmethod
    def _clean_list(cls, v: Any) -> Any:
        return clean_str_list(v)

    @field_validator(
        "minimum_experience", "maximum_experience", "minimum_relevant_experience", mode="before"
    )
    @classmethod
    def _parse_exp(cls, v: Any) -> Optional[float]:
        return _parse_years(v)

    @field_validator("minimum_score", "maximum_score", mode="before")
    @classmethod
    def _parse_score(cls, v: Any) -> Optional[float]:
        if v is None:
            return None
        try:
            score = float(v)
        except (TypeError, ValueError):
            return None
        return min(max(score, 0.0), 100.0)

    @field_validator("skills_match_all", "shortlisted_only", mode="before")
    @classmethod
    def _parse_bool(cls, v: Any) -> bool:
        if isinstance(v, bool):
            return v
        if v is None:
            return False
        return str(v).strip().lower() in {"true", "yes", "1", "all", "and"}

    def is_empty(self) -> bool:
        data = self.model_dump()
        data.pop("skills_match_all", None)
        return not any(
            bool(value) for value in data.values() if not isinstance(value, bool)
        ) and not self.shortlisted_only


JD_JSON_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["job_title", "required_skills", "preferred_skills", "minimum_experience_years"],
    "properties": {
        "job_title": {"type": ["string", "null"]},
        "seniority": {
            "type": ["string", "null"],
            "description": "One of Junior, Mid, Senior, Lead, Manager, Director, Executive",
        },
        "required_skills": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Skills the job description states as required or essential",
        },
        "preferred_skills": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Skills described as nice to have, preferred, desirable or a plus",
        },
        "minimum_experience_years": {"type": "number"},
        "maximum_experience_years": {"type": ["number", "null"]},
        "education_requirements": {"type": "array", "items": {"type": "string"}},
        "certifications": {"type": "array", "items": {"type": "string"}},
        "industry_requirements": {"type": "array", "items": {"type": "string"}},
        "responsibilities": {"type": "array", "items": {"type": "string"}},
        "location": {"type": ["string", "null"]},
        "employment_type": {"type": ["string", "null"]},
    },
}


SEARCH_JSON_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "skills": {"type": "array", "items": {"type": "string"}},
        "skills_match_all": {
            "type": "boolean",
            "description": "true when the query means every listed skill, false for any of them",
        },
        "minimum_experience": {"type": ["number", "null"]},
        "maximum_experience": {"type": ["number", "null"]},
        "minimum_relevant_experience": {"type": ["number", "null"]},
        "education_levels": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Doctorate, Masters, MBA, Bachelors, Diploma or High School",
        },
        "degrees": {"type": "array", "items": {"type": "string"}},
        "institutions": {"type": "array", "items": {"type": "string"}},
        "locations": {"type": "array", "items": {"type": "string"}},
        "companies": {"type": "array", "items": {"type": "string"}},
        "job_titles": {"type": "array", "items": {"type": "string"}},
        "industries": {"type": "array", "items": {"type": "string"}},
        "certifications": {"type": "array", "items": {"type": "string"}},
        "minimum_score": {"type": ["number", "null"]},
        "maximum_score": {"type": ["number", "null"]},
        "recommendations": {"type": "array", "items": {"type": "string"}},
        "statuses": {"type": "array", "items": {"type": "string"}},
        "shortlisted_only": {"type": "boolean"},
        "keywords": {"type": "array", "items": {"type": "string"}},
    },
}
