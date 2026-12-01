"""SQLAlchemy ORM entities.

The schema is normalised on purpose (requirement 20): skills, employment,
education and certifications each live in their own table so the recruiter table
can filter, sort and aggregate in SQL instead of unpacking JSON per row.

Raw LLM output is retained on the candidate row for audit only; it is never the
query path.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class SourceDocument(Base):
    """One physical CV file on disk plus its extracted plain text."""

    __tablename__ = "source_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    original_path: Mapped[str] = mapped_column(Text, nullable=False)
    stored_path: Mapped[Optional[str]] = mapped_column(Text)
    file_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    file_type: Mapped[str] = mapped_column(String(16), default="")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    extraction_method: Mapped[str] = mapped_column(String(32), default="text")
    is_scanned: Mapped[bool] = mapped_column(Boolean, default=False)
    # cv | cover_letter. Decided by filename and content, see cv_parser.classify.
    document_type: Mapped[str] = mapped_column(String(24), default="cv", index=True)
    parse_warnings: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    # Kept locally so re-extraction and duplicate detection never re-open the file.
    text_content: Mapped[Optional[str]] = mapped_column(Text)
    # For a cover letter: what was read out of it, so a letter that arrives
    # before its CV can be attached later without reading it again.
    letter_extraction: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)
    text_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    # Candidate has two foreign keys into this table (CV and cover letter), so
    # the join column has to be named explicitly.
    candidate: Mapped[Optional["Candidate"]] = relationship(
        back_populates="source_document",
        uselist=False,
        foreign_keys="Candidate.source_document_id",
    )


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_code: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    source_document_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("source_documents.id", ondelete="SET NULL"), index=True
    )

    # Contact
    name: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    email: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    phone_normalized: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    location: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    linkedin: Mapped[Optional[str]] = mapped_column(String(400))
    portfolio: Mapped[Optional[str]] = mapped_column(String(400))
    website: Mapped[Optional[str]] = mapped_column(String(400))

    # Professional
    current_job_title: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    current_company: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    total_experience_years: Mapped[Optional[float]] = mapped_column(Float, index=True)
    relevant_experience_years: Mapped[Optional[float]] = mapped_column(Float, index=True)
    # Recomputed from employment dates by Python, never trusted from the LLM.
    computed_experience_years: Mapped[Optional[float]] = mapped_column(Float)
    seniority_level: Mapped[Optional[str]] = mapped_column(String(40), index=True)
    career_progression: Mapped[Optional[str]] = mapped_column(Text)
    professional_summary: Mapped[Optional[str]] = mapped_column(Text)
    ai_summary: Mapped[Optional[str]] = mapped_column(Text)
    notice_period: Mapped[Optional[str]] = mapped_column(String(80), index=True)

    # Cover letter, when one was found alongside the CV.
    position_applied: Mapped[Optional[str]] = mapped_column(String(240), index=True)
    position_applied_source: Mapped[Optional[str]] = mapped_column(String(40))
    # Letters often name the employer but no role; that is worth showing too.
    company_applied_to: Mapped[Optional[str]] = mapped_column(String(240), index=True)
    cover_letter_document_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("source_documents.id", ondelete="SET NULL")
    )
    cover_letter_summary: Mapped[Optional[str]] = mapped_column(Text)

    # Denormalised "highest education" for fast table sorting; detail lives in education.
    highest_qualification: Mapped[Optional[str]] = mapped_column(String(120), index=True)
    highest_degree: Mapped[Optional[str]] = mapped_column(String(160))
    highest_specialization: Mapped[Optional[str]] = mapped_column(String(160))
    highest_institution: Mapped[Optional[str]] = mapped_column(String(240), index=True)
    graduation_year: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    education_rank: Mapped[int] = mapped_column(Integer, default=0, index=True)

    # Workflow
    status: Mapped[str] = mapped_column(String(40), default="New", index=True)
    is_shortlisted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    recruiter_notes: Mapped[Optional[str]] = mapped_column(Text)

    # Provenance
    processing_status: Mapped[str] = mapped_column(String(24), default="success", index=True)
    extraction_model: Mapped[Optional[str]] = mapped_column(String(120))
    extraction_version: Mapped[Optional[str]] = mapped_column(String(24))
    extraction_confidence: Mapped[Optional[float]] = mapped_column(Float)
    injection_flags: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    raw_extraction: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    source_document: Mapped[Optional[SourceDocument]] = relationship(
        back_populates="candidate", foreign_keys=[source_document_id]
    )
    cover_letter_document: Mapped[Optional[SourceDocument]] = relationship(
        foreign_keys=[cover_letter_document_id]
    )
    education: Mapped[List["Education"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", order_by="Education.order_index"
    )
    employment: Mapped[List["Employment"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", order_by="Employment.order_index"
    )
    skills: Mapped[List["Skill"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan"
    )
    certifications: Mapped[List["Certification"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan"
    )
    attributes: Mapped[List["CandidateAttribute"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan"
    )
    evidence: Mapped[List["SourceEvidence"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan"
    )
    scores: Mapped[List["CandidateScore"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan"
    )
    quality_flags: Mapped[List["DataQualityFlag"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan"
    )


class Education(Base):
    __tablename__ = "education"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    degree: Mapped[Optional[str]] = mapped_column(String(200))
    degree_normalized: Mapped[Optional[str]] = mapped_column(String(120), index=True)
    qualification_level: Mapped[Optional[str]] = mapped_column(String(60), index=True)
    level_rank: Mapped[int] = mapped_column(Integer, default=0, index=True)
    specialization: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    institution: Mapped[Optional[str]] = mapped_column(String(300), index=True)
    location: Mapped[Optional[str]] = mapped_column(String(200))
    start_year: Mapped[Optional[int]] = mapped_column(Integer)
    graduation_year: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    grade: Mapped[Optional[str]] = mapped_column(String(80))
    evidence: Mapped[Optional[str]] = mapped_column(Text)
    order_index: Mapped[int] = mapped_column(Integer, default=0)

    candidate: Mapped[Candidate] = relationship(back_populates="education")


class Employment(Base):
    __tablename__ = "employment"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    company: Mapped[Optional[str]] = mapped_column(String(300), index=True)
    job_title: Mapped[Optional[str]] = mapped_column(String(300), index=True)
    seniority_level: Mapped[Optional[str]] = mapped_column(String(40))
    location: Mapped[Optional[str]] = mapped_column(String(200))
    # Raw strings as written on the CV, preserved verbatim (requirement 37).
    start_date_raw: Mapped[Optional[str]] = mapped_column(String(80))
    end_date_raw: Mapped[Optional[str]] = mapped_column(String(80))
    # ISO YYYY-MM after normalisation; null when the CV was ambiguous.
    start_date: Mapped[Optional[str]] = mapped_column(String(10), index=True)
    end_date: Mapped[Optional[str]] = mapped_column(String(10))
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # False when the model judged the role outside the candidate's main field;
    # null when it did not say. Only False keeps a role out of relevant experience.
    is_relevant: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    duration_months: Mapped[Optional[int]] = mapped_column(Integer)
    responsibilities: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    achievements: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    industry: Mapped[Optional[str]] = mapped_column(String(120), index=True)
    evidence: Mapped[Optional[str]] = mapped_column(Text)
    order_index: Mapped[int] = mapped_column(Integer, default=0)

    candidate: Mapped[Candidate] = relationship(back_populates="employment")


class Skill(Base):
    __tablename__ = "skills"
    __table_args__ = (
        UniqueConstraint("candidate_id", "name_normalized", "category", name="uq_candidate_skill"),
        Index("ix_skill_lookup", "name_normalized", "candidate_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    name_normalized: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(40), default="technical", index=True)
    proficiency: Mapped[Optional[str]] = mapped_column(String(40))
    years: Mapped[Optional[float]] = mapped_column(Float)
    evidence: Mapped[Optional[str]] = mapped_column(Text)

    candidate: Mapped[Candidate] = relationship(back_populates="skills")


class Certification(Base):
    __tablename__ = "certifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    name_normalized: Mapped[str] = mapped_column(String(300), index=True)
    issuer: Mapped[Optional[str]] = mapped_column(String(200))
    year: Mapped[Optional[int]] = mapped_column(Integer)
    identifier: Mapped[Optional[str]] = mapped_column(String(120))
    evidence: Mapped[Optional[str]] = mapped_column(Text)

    candidate: Mapped[Candidate] = relationship(back_populates="certifications")


class CandidateAttribute(Base):
    """Free-form list values: industries, strengths, potential gaps, achievements."""

    __tablename__ = "candidate_attributes"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32), index=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    value_normalized: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0)

    candidate: Mapped[Candidate] = relationship(back_populates="attributes")


class SourceEvidence(Base):
    """Where a fact came from in the CV (requirement 13)."""

    __tablename__ = "source_evidence"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    field: Mapped[str] = mapped_column(String(80), index=True)
    value: Mapped[Optional[str]] = mapped_column(Text)
    evidence: Mapped[Optional[str]] = mapped_column(Text)
    confidence: Mapped[Optional[float]] = mapped_column(Float)
    verified_in_text: Mapped[Optional[bool]] = mapped_column(Boolean)

    candidate: Mapped[Candidate] = relationship(back_populates="evidence")


class JobDescription(Base):
    __tablename__ = "job_descriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    job_title: Mapped[Optional[str]] = mapped_column(String(200))
    seniority: Mapped[Optional[str]] = mapped_column(String(60))
    minimum_experience_years: Mapped[float] = mapped_column(Float, default=0.0)
    maximum_experience_years: Mapped[Optional[float]] = mapped_column(Float)
    location: Mapped[Optional[str]] = mapped_column(String(200))
    employment_type: Mapped[Optional[str]] = mapped_column(String(80))
    raw_text: Mapped[Optional[str]] = mapped_column(Text)
    responsibilities: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    education_requirements: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    minimum_education_rank: Mapped[int] = mapped_column(Integer, default=0)
    industry_requirements: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    source_filename: Mapped[Optional[str]] = mapped_column(String(300))
    extraction_model: Mapped[Optional[str]] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    requirements: Mapped[List["JobRequirement"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    scores: Mapped[List["CandidateScore"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobRequirement(Base):
    __tablename__ = "job_requirements"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("job_descriptions.id", ondelete="CASCADE"), index=True
    )
    # required_skill | preferred_skill | certification | industry | education
    kind: Mapped[str] = mapped_column(String(32), index=True)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    value_normalized: Mapped[str] = mapped_column(String(200), index=True)
    category: Mapped[Optional[str]] = mapped_column(String(40))
    weight: Mapped[float] = mapped_column(Float, default=1.0)

    job: Mapped[JobDescription] = relationship(back_populates="requirements")


class CandidateScore(Base):
    """A deterministic score for one candidate against one job description."""

    __tablename__ = "candidate_scores"
    __table_args__ = (
        UniqueConstraint("candidate_id", "job_id", name="uq_candidate_job_score"),
        Index("ix_score_ranking", "job_id", "overall_score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    job_id: Mapped[int] = mapped_column(
        ForeignKey("job_descriptions.id", ondelete="CASCADE"), index=True
    )

    overall_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    skills_score: Mapped[float] = mapped_column(Float, default=0.0)
    experience_score: Mapped[float] = mapped_column(Float, default=0.0)
    seniority_score: Mapped[float] = mapped_column(Float, default=0.0)
    education_score: Mapped[float] = mapped_column(Float, default=0.0)
    industry_score: Mapped[float] = mapped_column(Float, default=0.0)
    certification_score: Mapped[float] = mapped_column(Float, default=0.0)

    recommendation: Mapped[str] = mapped_column(String(40), default="Low Match", index=True)
    matched_requirements: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, default=list)
    missing_requirements: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, default=list)
    additional_strengths: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    # Full audit trail: inputs, sub-calculations and weights behind overall_score.
    breakdown: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, default=dict)
    weights: Mapped[Optional[Dict[str, float]]] = mapped_column(JSON, default=dict)
    engine_version: Mapped[str] = mapped_column(String(24), default="1.0")
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    candidate: Mapped[Candidate] = relationship(back_populates="scores")
    job: Mapped[JobDescription] = relationship(back_populates="scores")


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    directory: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    total_files: Mapped[int] = mapped_column(Integer, default=0)
    processed: Mapped[int] = mapped_column(Integer, default=0)
    successful: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[Optional[str]] = mapped_column(String(120))
    current_file: Mapped[Optional[str]] = mapped_column(String(300))
    error: Mapped[Optional[str]] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    entries: Mapped[List["ProcessingLog"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class ProcessingLog(Base):
    """Per-file record (requirement 39)."""

    __tablename__ = "processing_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("processing_jobs.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(300), index=True)
    file_path: Mapped[Optional[str]] = mapped_column(Text)
    candidate_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("candidates.id", ondelete="SET NULL")
    )
    candidate_code: Mapped[Optional[str]] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    stage: Mapped[Optional[str]] = mapped_column(String(40))
    error: Mapped[Optional[str]] = mapped_column(Text)
    model: Mapped[Optional[str]] = mapped_column(String(120))
    extraction_version: Mapped[Optional[str]] = mapped_column(String(24))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    job: Mapped[Optional[ProcessingJob]] = relationship(back_populates="entries")


class DuplicatePair(Base):
    __tablename__ = "duplicate_pairs"
    __table_args__ = (
        UniqueConstraint("candidate_a_id", "candidate_b_id", name="uq_duplicate_pair"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_a_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    candidate_b_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    similarity: Mapped[float] = mapped_column(Float, default=0.0)
    match_type: Mapped[str] = mapped_column(String(32), default="text")
    reasons: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DataQualityFlag(Base):
    """Detected inconsistency, surfaced for review rather than auto-corrected."""

    __tablename__ = "data_quality_flags"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(60), index=True)
    severity: Mapped[str] = mapped_column(String(16), default="warning")
    message: Mapped[str] = mapped_column(Text)
    field: Mapped[Optional[str]] = mapped_column(String(80))
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    candidate: Mapped[Candidate] = relationship(back_populates="quality_flags")


class AppState(Base):
    """Small facts the application keeps about itself, not about candidates.

    One row per key. It holds which version of the reading rules this database
    has already been taken through, so the maintenance passes that re-derive
    stored data are not repeated on every launch.
    """

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SavedFilter(Base):
    __tablename__ = "saved_filters"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    payload: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class WatchedFolder(Base):
    """A folder polled for new CVs (requirement: auto-sync).

    Processing is only triggered for files this table has not seen before, so a
    poll over an unchanged folder never calls the model.
    """

    __tablename__ = "watched_folders"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(Text, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    recursive: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=60)
    auto_score: Mapped[bool] = mapped_column(Boolean, default=True)
    last_scanned_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_triggered_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    files_seen: Mapped[int] = mapped_column(Integer, default=0)
    files_queued: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SeenFile(Base):
    """One file the watcher has already handled, keyed by path and content hash.

    A file that is edited in place changes hash and is picked up again; an
    unchanged file is never reprocessed.
    """

    __tablename__ = "seen_files"
    __table_args__ = (UniqueConstraint("path", "file_hash", name="uq_seen_file"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    folder_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("watched_folders.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(Text, index=True)
    filename: Mapped[str] = mapped_column(String(300))
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    modified_at: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LetterPairing(Base):
    """A cover letter uploaded together with a particular CV.

    Matching a letter to a candidate by name or email fails when the letter
    carries neither. When a recruiter uploads the two files as a pair, that
    intent is recorded here and beats any guesswork.
    """

    __tablename__ = "letter_pairings"

    id: Mapped[int] = mapped_column(primary_key=True)
    letter_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    cv_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RemovedFile(Base):
    """A CV a recruiter removed. Only the file's hash is kept.

    Without it the next folder run would read the file again and quietly bring
    the candidate back. Uploading the file again clears the entry.
    """

    __tablename__ = "removed_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    file_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    removed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    detail: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
