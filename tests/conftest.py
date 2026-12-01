"""Shared test fixtures.

Every test runs against a throwaway SQLite file and never contacts the LLM.
Anything that needs a model response uses a fake provider.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

# Tests must never reach the real install. Set before the application loads its
# .env (which does not override these): a stray background thread or an
# unpatched provider would otherwise write to the developer's database or send
# CVs to their model server.
_SANDBOX = Path(tempfile.mkdtemp(prefix="ats-tests-"))
os.environ.update({
    "DATABASE_PATH": str(_SANDBOX / "ats.db"),
    "CV_DIRECTORY": str(_SANDBOX / "cvs"),
    "EXPORT_DIRECTORY": str(_SANDBOX / "exports"),
    "LOG_DIRECTORY": str(_SANDBOX / "logs"),
    # Nothing listens here, so an accidental real model call fails at once.
    "LLM_BASE_URL": "http://127.0.0.1:9/v1",
})

# Nor may a developer's own .env: results would differ from machine to machine.
import dotenv  # noqa: E402

dotenv.load_dotenv = lambda *args, **kwargs: False

from backend.core import config as _config  # noqa: E402

# The install's saved Settings-page overrides must not shape test results either.
_config.RUNTIME_SETTINGS_FILE = _SANDBOX / "settings.json"

from backend.core.config import get_settings, reset_settings_cache  # noqa: E402
from backend.services.llm.base import (  # noqa: E402
    ChatMessage,
    HealthStatus,
    LLMResponse,
    LocalLLMProvider,
)


@pytest.fixture(scope="function")
def temp_db(tmp_path, monkeypatch) -> Iterator[Any]:
    """A fresh database per test."""
    from backend.database import session as session_module

    db_path = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("EXPORT_DIRECTORY", str(tmp_path / "exports"))
    monkeypatch.setenv("CV_DIRECTORY", str(tmp_path / "cvs"))
    monkeypatch.setenv("LOG_DIRECTORY", str(tmp_path / "logs"))
    reset_settings_cache()
    session_module.reset_engine()

    session_module.init_db()
    yield session_module

    # A job thread still working after the test would open a fresh connection to
    # whatever database is configured by then, and fail in the next test.
    from backend.services.batch import runner

    deadline = time.time() + 30
    while runner.running_job_ids() and time.time() < deadline:
        time.sleep(0.05)

    session_module.reset_engine()
    reset_settings_cache()


@pytest.fixture
def db(temp_db):
    """An open session bound to the throwaway database."""
    session = temp_db.get_session_factory()()
    try:
        yield session
        session.commit()
    finally:
        session.close()


class FakeProvider(LocalLLMProvider):
    """Returns canned payloads so tests never depend on a running model."""

    name = "fake"

    def __init__(self, responses: List[str] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: List[List[ChatMessage]] = []
        # Whether reasoning was asked for on each structured call.
        self.thought: List[bool] = []

    def _next(self) -> str:
        if not self.responses:
            return "{}"
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]

    def generate(self, messages, *, temperature=None, max_tokens=None, stop=None) -> LLMResponse:
        self.calls.append(list(messages))
        return LLMResponse(text=self._next(), model="fake-model", duration_ms=1)

    def generate_structured(
        self, messages, *, json_schema, schema_name="response", temperature=None,
        max_tokens=None, think=False,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        self.thought.append(bool(think))
        return LLMResponse(
            text=self._next(), model="fake-model", duration_ms=1, used_json_schema=True
        )

    def health_check(self) -> HealthStatus:
        return HealthStatus(
            available=True, provider="fake", base_url="fake://", model="fake-model",
            detail="Fake provider.", model_present=True,
        )


@pytest.fixture
def fake_provider(monkeypatch):
    """Install a fake LLM provider for the duration of a test."""
    provider = FakeProvider()

    def install(*responses: str) -> FakeProvider:
        provider.responses = list(responses)
        return provider

    from backend.services.llm import factory

    monkeypatch.setattr(factory, "get_provider", lambda: provider)
    provider.install = install  # type: ignore[attr-defined]
    return provider


@pytest.fixture
def sample_cv_dir() -> Path:
    """The generated sample CVs, created on demand."""
    directory = BASE_DIR / "cv_uploads" / "samples"
    if not directory.exists() or not any(directory.glob("*.*")):
        from scripts.generate_sample_data import generate

        generate()
    return directory


def minimal_extraction(**overrides: Any) -> Dict[str, Any]:
    """A valid CVExtraction payload for tests to adapt."""
    payload: Dict[str, Any] = {
        "candidate": {
            "name": "Test Candidate",
            "email": "test.candidate@example.com",
            "phone": "+44 7700 900999",
            "location": "London, UK",
            "linkedin": None, "portfolio": None, "website": None,
        },
        "professional": {
            "current_job_title": "Senior Data Engineer",
            "current_company": "Northgate Payments",
            "total_experience_years": None,
            "relevant_experience_years": None,
            "notice_period": None,
            "industries": ["Fintech"],
            "career_progression": None,
            "professional_summary": None,
        },
        "education": [
            {
                "degree": "MSc Data Science", "specialization": None,
                "institution": "University of Edinburgh", "location": None,
                "start_year": 2017, "graduation_year": 2018, "grade": None, "evidence": None,
            }
        ],
        "experience": [
            {
                "company": "Northgate Payments", "job_title": "Senior Data Engineer",
                "location": "London", "start_date": "March 2021", "end_date": None,
                "is_current": True, "industry": "Fintech",
                "responsibilities": ["Built Python pipelines"], "achievements": [], "evidence": None,
            },
            {
                "company": "Kestrel Analytics", "job_title": "Data Engineer",
                "location": "London", "start_date": "June 2018", "end_date": "February 2021",
                "is_current": False, "industry": "Analytics",
                "responsibilities": [], "achievements": [], "evidence": None,
            },
        ],
        "skills": {
            "technical": [], "programming_languages": ["Python", "SQL"], "frameworks": ["Airflow"],
            "databases": ["Snowflake", "PostgreSQL"], "cloud": ["AWS"], "tools": ["Docker"],
            "domain": ["Fintech"], "soft_skills": [], "languages": ["English"],
        },
        "certifications": [
            {"name": "AWS Certified Data Analytics", "issuer": "AWS", "year": 2022,
             "identifier": None, "evidence": None}
        ],
        "achievements": [], "strengths": ["Python"], "potential_gaps": [], "evidence": [],
    }
    payload.update(overrides)
    return payload


SAMPLE_CV_TEXT = """Test Candidate
Senior Data Engineer
test.candidate@example.com | +44 7700 900999 | London, UK

Senior Data Engineer, Northgate Payments (March 2021 - Present)
- Built Python pipelines with Airflow on AWS
- Snowflake and PostgreSQL warehouses, Docker for local development

Data Engineer, Kestrel Analytics (June 2018 - February 2021)

Education: MSc Data Science, University of Edinburgh, 2018

Skills: Python, SQL, Airflow, Snowflake, PostgreSQL, AWS, Docker
Certifications: AWS Certified Data Analytics (2022)
Industries: Fintech
Languages: English
"""
