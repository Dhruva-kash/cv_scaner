"""Request and response models for the HTTP API."""
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Optional

from fastapi import Path, Query
from pydantic import BaseModel, Field

from backend.schemas.jd import SearchFilters


# SQLite stores a row id as a signed 64-bit integer. A larger number reaches the
# driver and raises OverflowError, so every id parameter is bounded here instead:
# an id outside the range is a bad request, not a server error.
SQLITE_MAX_ROW_ID = 9223372036854775807

RowId = Annotated[int, Path(ge=1, le=SQLITE_MAX_ROW_ID)]
OptionalRowId = Annotated[Optional[int], Query(ge=1, le=SQLITE_MAX_ROW_ID)]
BodyRowId = Annotated[int, Field(ge=1, le=SQLITE_MAX_ROW_ID)]


class ScanRequest(BaseModel):
    directory: str
    recursive: bool = True


class ProcessRequest(BaseModel):
    directory: str
    recursive: bool = True
    force: bool = Field(default=False, description="Re-extract files already in the database.")


class ReprocessRequest(BaseModel):
    paths: List[str] = Field(default_factory=list)
    candidate_ids: List[BodyRowId] = Field(default_factory=list)


class JobDescriptionRequest(BaseModel):
    name: str
    text: str
    activate: bool = True
    job_id: Optional[BodyRowId] = Field(
        default=None, description="Update an existing job instead of creating one."
    )


class JobUpdateRequest(BaseModel):
    """Manual correction of extracted requirements."""

    name: Optional[str] = None
    job_title: Optional[str] = None
    seniority: Optional[str] = None
    minimum_experience_years: Optional[float] = None
    maximum_experience_years: Optional[float] = None
    required_skills: Optional[List[str]] = None
    preferred_skills: Optional[List[str]] = None
    education_requirements: Optional[List[str]] = None
    certifications: Optional[List[str]] = None
    industry_requirements: Optional[List[str]] = None


class SearchRequest(BaseModel):
    filters: SearchFilters = Field(default_factory=SearchFilters)
    job_id: Optional[BodyRowId] = None
    sort_by: str = "score"
    sort_desc: bool = True
    page: int = Field(default=1, ge=1, le=1_000_000)
    page_size: int = 50
    include_failed: bool = False


class NaturalLanguageSearchRequest(BaseModel):
    query: str
    job_id: Optional[BodyRowId] = None
    page: int = Field(default=1, ge=1, le=1_000_000)
    page_size: int = 50
    sort_by: str = "score"
    sort_desc: bool = True


class CandidateUpdateRequest(BaseModel):
    status: Optional[str] = None
    is_shortlisted: Optional[bool] = None
    recruiter_notes: Optional[str] = None


class BulkUpdateRequest(BaseModel):
    candidate_ids: List[BodyRowId]
    status: Optional[str] = None
    is_shortlisted: Optional[bool] = None


class CompareRequest(BaseModel):
    candidate_ids: List[BodyRowId]
    job_id: Optional[BodyRowId] = None


class RemoveCandidatesRequest(BaseModel):
    candidate_ids: List[BodyRowId]


class ExportRequest(BaseModel):
    scope: str = Field(default="all", description="all | filtered | shortlist | selection")
    filters: SearchFilters = Field(default_factory=SearchFilters)
    candidate_ids: List[BodyRowId] = Field(default_factory=list)
    job_id: Optional[BodyRowId] = None
    filename: Optional[str] = None


class SettingsUpdateRequest(BaseModel):
    """Partial settings patch. Only supplied sections are changed."""

    llm: Optional[Dict[str, Any]] = None
    ats: Optional[Dict[str, Any]] = None
    storage: Optional[Dict[str, Any]] = None
    ocr: Optional[Dict[str, Any]] = None
    processing: Optional[Dict[str, Any]] = None
    statuses: Optional[List[str]] = None
    log_level: Optional[str] = None


class DuplicateReviewRequest(BaseModel):
    decision: str = Field(description="confirmed | dismissed | merged")


class SavedFilterRequest(BaseModel):
    name: str
    filters: SearchFilters
    job_id: Optional[BodyRowId] = None


class DashboardRequest(BaseModel):
    filters: SearchFilters = Field(default_factory=SearchFilters)
    job_id: Optional[BodyRowId] = None


class ApiMessage(BaseModel):
    ok: bool = True
    message: str = ""
    detail: Optional[Dict[str, Any]] = None


class WatchFolderRequest(BaseModel):
    path: str
    recursive: bool = True
    interval_seconds: int = Field(default=60, ge=15, le=3600)
    auto_score: bool = True
    seed_existing: bool = Field(
        default=True,
        description="Mark files already in the folder as seen so they are not reprocessed.",
    )


class ModelTierRequest(BaseModel):
    tier: str = Field(description="accurate | lighter")


class ShutdownRequest(BaseModel):
    """Stopping the application is deliberate, so it is asked for explicitly.

    The body also means a browser must send a preflight for it, which keeps a
    random page on the internet from stopping a local application.
    """

    confirm: bool = Field(description="Must be true; stopping is not a side effect")
    force: bool = Field(default=False, description="Stop even while CVs are being read")


class ModelPullRequest(BaseModel):
    model: str = Field(description="Ollama model name to pull")
    use_when_done: bool = Field(default=False, description="Switch to the model once it is installed")


class ModelUseRequest(BaseModel):
    model: str = Field(description="An installed model to use from now on")
