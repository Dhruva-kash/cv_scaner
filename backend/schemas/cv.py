"""The structured CV contract the local LLM must satisfy.

Every field is optional by design. A model that cannot find a fact must return
null or an empty list rather than inventing one (requirement 12), so validation
treats absence as a legitimate answer and only rejects malformed shapes.

Validators here also strip the "Not Found" / "N/A" placeholder strings that small
models emit instead of null, so downstream code sees a single empty representation.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

# Placeholder strings small models return in place of null.
_NULL_TOKENS = {
    "", "n/a", "na", "none", "null", "not found", "not mentioned", "not specified",
    "not available", "not provided", "unknown", "unspecified", "-", "--", "nil",
    "not listed", "no", "not stated", "missing",
}

SKILL_CATEGORIES = (
    "technical",
    "programming_languages",
    "frameworks",
    "databases",
    "cloud",
    "tools",
    "domain",
    "soft_skills",
    "languages",
)


def clean_str(value: Any) -> Optional[str]:
    """Collapse placeholder text and whitespace to ``None``."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return str(value)
    if not isinstance(value, str):
        return None
    text = " ".join(value.split()).strip()
    if text.lower().strip(".:") in _NULL_TOKENS:
        return None
    return text or None


def clean_str_list(value: Any) -> List[str]:
    """Normalise anything list-shaped into a de-duplicated list of clean strings."""
    if value is None:
        return []
    if isinstance(value, str):
        value = re.split(r"[;\n]|,(?![^(]*\))", value)
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, (list, tuple, set)):
        return []

    out: List[str] = []
    seen: set[str] = set()
    for item in value:
        if isinstance(item, dict):
            item = item.get("name") or item.get("value") or item.get("text") or item.get("title")
        cleaned = clean_str(item)
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            out.append(cleaned)
    return out


class LenientModel(BaseModel):
    """Base that tolerates extra keys from chatty models but never invents fields."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True, populate_by_name=True)


class CandidateContact(LenientModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    linkedin: Optional[str] = None
    portfolio: Optional[str] = None
    website: Optional[str] = None

    @field_validator("*", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, v: Optional[str]) -> Optional[str]:
        if not v:
            return None
        match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", v)
        return match.group(0).lower() if match else None


class ProfessionalProfile(LenientModel):
    current_job_title: Optional[str] = None
    current_company: Optional[str] = None
    total_experience_years: Optional[float] = None
    relevant_experience_years: Optional[float] = None
    notice_period: Optional[str] = None
    industries: List[str] = Field(default_factory=list)
    career_progression: Optional[str] = None
    professional_summary: Optional[str] = None

    @field_validator(
        "current_job_title", "current_company", "notice_period", "career_progression",
        "professional_summary", mode="before",
    )
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator("industries", mode="before")
    @classmethod
    def _clean_list(cls, v: Any) -> Any:
        return clean_str_list(v)

    @field_validator("total_experience_years", "relevant_experience_years", mode="before")
    @classmethod
    def _parse_years(cls, v: Any) -> Optional[float]:
        """Accept 6, '6.5', '6+ years', '6-7 years'; reject anything implausible."""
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
            if re.search(r"\bmonths?\b", text, re.I) and years > 11:
                years = round(years / 12.0, 2)
        if years < 0 or years > 60:
            return None
        return round(years, 2)


class EducationEntry(LenientModel):
    degree: Optional[str] = None
    specialization: Optional[str] = None
    institution: Optional[str] = None
    location: Optional[str] = None
    start_year: Optional[int] = None
    graduation_year: Optional[int] = None
    grade: Optional[str] = None
    evidence: Optional[str] = None

    @field_validator("degree", "specialization", "institution", "location", "grade", "evidence", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator("start_year", "graduation_year", mode="before")
    @classmethod
    def _parse_year(cls, v: Any) -> Optional[int]:
        if v is None or isinstance(v, bool):
            return None
        text = str(v)
        match = re.search(r"(19|20)\d{2}", text)
        if not match:
            return None
        year = int(match.group(0))
        # Reject dates a CV cannot plausibly carry.
        return year if 1940 <= year <= 2100 else None

    @model_validator(mode="after")
    def _require_content(self) -> "EducationEntry":
        if not any([self.degree, self.institution, self.specialization]):
            raise ValueError("education entry has no degree, institution or specialization")
        return self


# An end date that means "still in this job", in English and the languages CVs
# most often arrive in (dates are copied as written).
_CURRENT_END_RE = re.compile(
    r"\b(present|current(?:ly)?|now|till\s+date|to\s+date|ongoing|heute|aktuell|derzeit|jetzt|"
    r"présent|aujourd'hui|actuel(?:le)?|en\s+cours|actualidad|presente|actual(?:mente)?|hoy|"
    r"atual(?:mente)?|oggi|attuale|in\s+corso|heden)\b",
    re.I,
)


class ExperienceEntry(LenientModel):
    company: Optional[str] = None
    job_title: Optional[str] = None
    location: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    is_current: bool = False
    # True when the role is in the candidate's main professional field. Relevant
    # experience is computed from the dates of these roles, never taken from the
    # model as a number.
    is_relevant: Optional[bool] = None
    industry: Optional[str] = None
    responsibilities: List[str] = Field(default_factory=list)
    achievements: List[str] = Field(default_factory=list)
    evidence: Optional[str] = None

    @field_validator("company", "job_title", "location", "industry", "evidence", "start_date", "end_date", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator("responsibilities", "achievements", mode="before")
    @classmethod
    def _clean_list(cls, v: Any) -> Any:
        return clean_str_list(v)

    @field_validator("is_current", mode="before")
    @classmethod
    def _parse_bool(cls, v: Any) -> bool:
        if isinstance(v, bool):
            return v
        return str(v).strip().lower() in {"true", "yes", "1", "current", "present"}

    @field_validator("is_relevant", mode="before")
    @classmethod
    def _parse_optional_bool(cls, v: Any) -> Optional[bool]:
        if v is None or isinstance(v, bool):
            return v
        text = str(v).strip().lower()
        if text in {"true", "yes", "1", "relevant"}:
            return True
        if text in {"false", "no", "0", "unrelated", "not relevant"}:
            return False
        return None

    @model_validator(mode="after")
    def _infer_current(self) -> "ExperienceEntry":
        if self.end_date and _CURRENT_END_RE.search(self.end_date):
            self.is_current = True
            self.end_date = None
        return self

    @model_validator(mode="after")
    def _require_content(self) -> "ExperienceEntry":
        if not any([self.company, self.job_title]):
            raise ValueError("experience entry has neither company nor job title")
        return self


class SkillSet(LenientModel):
    technical: List[str] = Field(default_factory=list)
    programming_languages: List[str] = Field(default_factory=list)
    frameworks: List[str] = Field(default_factory=list)
    databases: List[str] = Field(default_factory=list)
    cloud: List[str] = Field(default_factory=list)
    tools: List[str] = Field(default_factory=list)
    domain: List[str] = Field(default_factory=list)
    soft_skills: List[str] = Field(default_factory=list)
    languages: List[str] = Field(default_factory=list)

    @field_validator("*", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str_list(v)

    def all_pairs(self) -> List[tuple[str, str]]:
        """Yield ``(skill, category)`` across every category."""
        pairs: List[tuple[str, str]] = []
        for category in SKILL_CATEGORIES:
            for skill in getattr(self, category, []):
                pairs.append((skill, category))
        return pairs

    def total(self) -> int:
        return sum(len(getattr(self, c, [])) for c in SKILL_CATEGORIES)


class CertificationEntry(LenientModel):
    name: Optional[str] = None
    issuer: Optional[str] = None
    year: Optional[int] = None
    identifier: Optional[str] = None
    evidence: Optional[str] = None

    @field_validator("name", "issuer", "identifier", "evidence", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator("year", mode="before")
    @classmethod
    def _parse_year(cls, v: Any) -> Optional[int]:
        if v is None:
            return None
        match = re.search(r"(19|20)\d{2}", str(v))
        return int(match.group(0)) if match else None

    @model_validator(mode="after")
    def _require_name(self) -> "CertificationEntry":
        if not self.name:
            raise ValueError("certification entry has no name")
        return self


class EvidenceItem(LenientModel):
    """Provenance for one important extracted fact (requirement 13)."""

    field: str
    value: Optional[str] = None
    evidence: Optional[str] = None
    confidence: Optional[float] = None

    @field_validator("field", "value", "evidence", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return clean_str(v)

    @field_validator("confidence", mode="before")
    @classmethod
    def _clamp(cls, v: Any) -> Optional[float]:
        if v is None:
            return None
        try:
            value = float(v)
        except (TypeError, ValueError):
            return None
        # Models occasionally emit percentages instead of a 0-1 fraction.
        if value > 1.0:
            value = value / 100.0
        return round(min(max(value, 0.0), 1.0), 3)

    @model_validator(mode="after")
    def _require_field(self) -> "EvidenceItem":
        if not self.field:
            raise ValueError("evidence item has no field name")
        return self


def _keep_valid_rows(value: Any, model: type[LenientModel]) -> List[Any]:
    """Validate each row independently and drop the ones that fail.

    Requirement 8: a single malformed employment or education entry must not
    fail an otherwise usable CV. Rows are validated here, before the list field
    itself is validated, so a bad row is discarded rather than raised.
    """
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []

    # A weaker model sometimes lists rows as bare strings ("MSc Data Science,
    # Edinburgh, 2018"). For education and certifications the text is the row's
    # main field, so keep it. A job cannot be counted without separate dates,
    # so a string there is still dropped.
    text_field = {EducationEntry: "degree", CertificationEntry: "name"}.get(model)

    kept: List[Any] = []
    for item in value:
        if isinstance(item, str) and text_field and item.strip():
            item = {text_field: item}
        if not isinstance(item, dict) or not item:
            continue
        try:
            kept.append(model.model_validate(item))
        except ValidationError:
            # The row carried nothing usable, e.g. an employment entry with
            # neither a company nor a job title.
            continue
    return kept


class CVExtraction(LenientModel):
    """Top-level object returned by the CV extraction prompt."""

    candidate: CandidateContact = Field(default_factory=CandidateContact)
    professional: ProfessionalProfile = Field(default_factory=ProfessionalProfile)
    education: List[EducationEntry] = Field(default_factory=list)
    experience: List[ExperienceEntry] = Field(default_factory=list)
    skills: SkillSet = Field(default_factory=SkillSet)
    certifications: List[CertificationEntry] = Field(default_factory=list)
    achievements: List[str] = Field(default_factory=list)
    strengths: List[str] = Field(default_factory=list)
    potential_gaps: List[str] = Field(default_factory=list)
    evidence: List[EvidenceItem] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce_sections(cls, data: Any) -> Any:
        """Accept the section shapes weaker models produce instead of failing the CV.

        ``"candidate": null`` or a flat list of skills used to reject the whole
        extraction, losing every other fact in it.
        """
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for key, text_field in (("candidate", "name"), ("professional", "professional_summary"), ("skills", None)):
            value = data.get(key)
            if isinstance(value, dict):
                continue
            if key == "skills" and isinstance(value, (list, str)) and value:
                data[key] = {"technical": value}
            elif text_field and isinstance(value, str) and value.strip():
                data[key] = {text_field: value}
            else:
                data[key] = {}
        return data

    @field_validator("achievements", "strengths", "potential_gaps", mode="before")
    @classmethod
    def _clean_list(cls, v: Any) -> Any:
        return clean_str_list(v)

    @field_validator("education", mode="before")
    @classmethod
    def _clean_education(cls, v: Any) -> Any:
        return _keep_valid_rows(v, EducationEntry)

    @field_validator("experience", mode="before")
    @classmethod
    def _clean_experience(cls, v: Any) -> Any:
        return _keep_valid_rows(v, ExperienceEntry)

    @field_validator("certifications", mode="before")
    @classmethod
    def _clean_certifications(cls, v: Any) -> Any:
        return _keep_valid_rows(v, CertificationEntry)

    @field_validator("evidence", mode="before")
    @classmethod
    def _clean_evidence(cls, v: Any) -> Any:
        return _keep_valid_rows(v, EvidenceItem)

    def has_minimum_content(self) -> bool:
        """True when the extraction carries enough to be worth a database row."""
        return bool(
            self.candidate.name
            or self.candidate.email
            or self.experience
            or self.education
            or self.skills.total() > 0
        )


# ---------------------------------------------------------------------------
# JSON Schema for constrained decoding
# ---------------------------------------------------------------------------

def _str_or_null(description: str) -> Dict[str, Any]:
    return {"type": ["string", "null"], "description": description}


def _str_array(description: str) -> Dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description}


CV_JSON_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    # Neither potential_gaps nor an evidence array is asked for: nothing reads
    # the first, and the second had the model quote the document back at a
    # fifth of its output. The quotes are located in code after the reading.
    "required": [
        "candidate", "professional", "education", "experience", "skills",
        "certifications", "achievements", "strengths",
    ],
    "properties": {
        "candidate": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "email", "phone", "location", "linkedin", "portfolio", "website"],
            "properties": {
                "name": _str_or_null("Full name exactly as written on the CV"),
                "email": _str_or_null("Email address"),
                "phone": _str_or_null("Phone number"),
                "location": _str_or_null("City, region or country"),
                "linkedin": _str_or_null("LinkedIn URL"),
                "portfolio": _str_or_null("Portfolio or GitHub URL"),
                "website": _str_or_null("Personal website URL"),
            },
        },
        "professional": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "current_job_title", "current_company", "total_experience_years",
                "relevant_experience_years", "notice_period", "industries",
                "career_progression", "professional_summary",
            ],
            "properties": {
                "current_job_title": _str_or_null("Most recent job title"),
                "current_company": _str_or_null("Most recent employer"),
                "total_experience_years": {
                    "type": ["number", "null"],
                    "description": "Total years of experience only when the CV states it in words; otherwise null. Never calculate it.",
                },
                "relevant_experience_years": {
                    "type": ["number", "null"],
                    "description": "Years in the candidate's main field only when the CV states it in words; otherwise null. Never calculate it.",
                },
                "notice_period": _str_or_null("Notice period if stated"),
                "industries": _str_array("Industries the candidate has worked in"),
                "career_progression": _str_or_null("One sentence on how the career progressed"),
                "professional_summary": _str_or_null("Summary section text from the CV, if present"),
            },
        },
        "education": {
            "type": "array",
            # Degrees, diplomas and the courses people list as education add up on a
            # long CV; the pipeline warns when this is reached.
            "maxItems": 12,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "degree", "specialization", "institution", "location",
                    "start_year", "graduation_year", "grade", "evidence",
                ],
                "properties": {
                    "degree": _str_or_null("Degree name, e.g. Bachelor of Technology"),
                    "specialization": _str_or_null("Field of study"),
                    "institution": _str_or_null("College or university name"),
                    "location": _str_or_null("Institution location"),
                    "start_year": {
                        "type": ["integer", "null"],
                        "description": "Year the studies began, only when the CV shows a range such as 2016 - 2020; otherwise null",
                    },
                    "graduation_year": {
                        "type": ["integer", "null"],
                        "description": "Year the degree was completed or is expected. A single year beside a degree is this year",
                    },
                    "grade": _str_or_null("GPA, percentage or class"),
                    "evidence": _str_or_null("Short quote from the CV supporting this entry"),
                },
            },
        },
        "experience": {
            "type": "array",
            # Contractors list many short roles; each one cut here is missing
            # from total experience, so the pipeline warns when this is reached.
            "maxItems": 30,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "company", "job_title", "location", "start_date", "end_date",
                    "is_current", "is_relevant", "industry", "responsibilities", "achievements", "evidence",
                ],
                "properties": {
                    "company": _str_or_null("Employer name"),
                    "job_title": _str_or_null("Job title held. Each title held at one employer is its own entry"),
                    "location": _str_or_null("Work location"),
                    "start_date": _str_or_null("Start date as written, e.g. June 2019 or 06/2019"),
                    "end_date": _str_or_null("End date as written, or null when current"),
                    "is_current": {"type": "boolean"},
                    "is_relevant": {
                        "type": ["boolean", "null"],
                        "description": (
                            "True when the role is in the candidate's main professional field, including earlier "
                            "or junior roles in the same area; false only when it is clearly in an unrelated field"
                        ),
                    },
                    "industry": _str_or_null("Industry of this employer"),
                    # The CV's own bullet lines are read off the document in
                    # code, so copying them here is paid for twice - and on a
                    # CPU each line costs seconds. A couple is enough to cover
                    # a layout the code cannot follow.
                    "responsibilities": {
                        **_str_array("Up to three responsibilities, shortened; the CV's own lines are read separately"),
                        "maxItems": 3,
                    },
                    "achievements": {
                        **_str_array("Up to two achievements, shortened"),
                        "maxItems": 2,
                    },
                    "evidence": _str_or_null("Short quote from the CV supporting this entry"),
                },
            },
        },
        "skills": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "technical", "programming_languages", "frameworks", "databases",
                "cloud", "tools", "domain", "soft_skills", "languages",
            ],
            "properties": {
                "technical": _str_array("General technical skills"),
                "programming_languages": _str_array("Programming languages"),
                "frameworks": _str_array("Frameworks and libraries"),
                "databases": _str_array("Databases and data stores"),
                "cloud": _str_array("Cloud platforms and services"),
                "tools": _str_array("Tools and platforms"),
                "domain": _str_array("Domain or business skills"),
                "soft_skills": _str_array("Soft skills stated on the CV"),
                "languages": _str_array("Spoken languages"),
            },
        },
        "certifications": {
            "type": "array",
            # An IT CV can carry a dozen; the pipeline warns when this is reached.
            "maxItems": 24,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "issuer", "year", "identifier", "evidence"],
                "properties": {
                    "name": _str_or_null("Certification name"),
                    "issuer": _str_or_null("Issuing body"),
                    "year": {"type": ["integer", "null"]},
                    "identifier": _str_or_null("Credential ID"),
                    "evidence": _str_or_null("Short quote from the CV"),
                },
            },
        },
        "achievements": {**_str_array("Notable achievements stated on the CV"), "maxItems": 8},
        "strengths": {**_str_array("Job-relevant strengths supported by the CV"), "maxItems": 6},
    },
}
