"""Application configuration.

Settings are layered: built-in defaults -> .env file -> environment variables ->
runtime overrides persisted in ``data/settings.json`` (edited from the Settings
page). Nothing here requires a code change to retune the deployment.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, model_validator

if getattr(sys, "frozen", False):
    # PyInstaller bundle: data lives next to the .exe, bundled assets in _MEIPASS
    BASE_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(sys._MEIPASS)  # type: ignore[attr-defined]
else:
    BASE_DIR = Path(__file__).resolve().parents[2]
    BUNDLE_DIR = BASE_DIR

load_dotenv(BASE_DIR / ".env")

RUNTIME_SETTINGS_FILE = BASE_DIR / "data" / "settings.json"


def _env(key: str, default: str) -> str:
    value = os.getenv(key)
    return default if value is None or value == "" else value


def _env_int(key: str, default: int) -> int:
    try:
        return int(_env(key, str(default)))
    except ValueError:
        return default


def _env_float(key: str, default: float) -> float:
    try:
        return float(_env(key, str(default)))
    except ValueError:
        return default


def _env_bool(key: str, default: bool) -> bool:
    return _env(key, "true" if default else "false").strip().lower() in {"1", "true", "yes", "on"}


class LLMSettings(BaseModel):
    """Connection details for an OpenAI-compatible local inference server."""

    provider: str = Field(default_factory=lambda: _env("LLM_PROVIDER", "ollama"))
    base_url: str = Field(default_factory=lambda: _env("LLM_BASE_URL", "http://localhost:11434/v1"))
    model: str = Field(default_factory=lambda: _env("LLM_MODEL", "qwen3:14b"))
    api_key: str = Field(default_factory=lambda: _env("LLM_API_KEY", "local"))
    temperature: float = Field(default_factory=lambda: _env_float("LLM_TEMPERATURE", 0.0))
    top_p: float = Field(default_factory=lambda: _env_float("LLM_TOP_P", 0.9))
    # Room for the longest CV that max_input_chars allows, the prompt, and a full
    # reply. At 8192 a long CV and its reply overflowed the window, and the model
    # lost part of the CV (often the older roles) without any error.
    context_length: int = Field(default_factory=lambda: _env_int("LLM_CONTEXT_LENGTH", 12288))
    max_output_tokens: int = Field(default_factory=lambda: _env_int("LLM_MAX_OUTPUT_TOKENS", 6000))
    # Per request. An 8B model on a laptop CPU took 7-26 minutes per CV in testing
    # (the longest for a CV trimmed to the input limit), and the recommended 14B
    # model is about twice as slow; at the old 180 s nearly every CV failed on
    # hardware without a GPU.
    timeout_seconds: int = Field(default_factory=lambda: _env_int("LLM_TIMEOUT", 7200))
    batch_size: int = Field(default_factory=lambda: _env_int("LLM_BATCH_SIZE", 1))
    max_retries: int = Field(default_factory=lambda: _env_int("LLM_MAX_RETRIES", 2))
    use_json_schema: bool = Field(default_factory=lambda: _env_bool("LLM_USE_JSON_SCHEMA", True))
    # Characters of CV text sent to the model. Guards the context window without
    # requiring a tokenizer for every candidate model.
    max_input_chars: int = Field(default_factory=lambda: _env_int("LLM_MAX_INPUT_CHARS", 18000))
    strip_thinking_tags: bool = Field(default_factory=lambda: _env_bool("LLM_STRIP_THINKING", True))

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")


class ATSWeights(BaseModel):
    """Scoring weights. Must sum to 100; the engine renormalises if they do not."""

    skills: float = Field(default_factory=lambda: _env_float("ATS_W_SKILLS", 35.0), ge=0)
    experience: float = Field(default_factory=lambda: _env_float("ATS_W_EXPERIENCE", 25.0), ge=0)
    seniority: float = Field(default_factory=lambda: _env_float("ATS_W_SENIORITY", 15.0), ge=0)
    education: float = Field(default_factory=lambda: _env_float("ATS_W_EDUCATION", 10.0), ge=0)
    industry: float = Field(default_factory=lambda: _env_float("ATS_W_INDUSTRY", 10.0), ge=0)
    certifications: float = Field(
        default_factory=lambda: _env_float("ATS_W_CERTIFICATIONS", 5.0), ge=0
    )

    @model_validator(mode="after")
    def _at_least_one_weight(self) -> "ATSWeights":
        """At least one dimension has to carry weight.

        A negative weight is refused above. All six at zero would leave nothing
        to renormalise, and every candidate would score the same, which reads as
        a working ranking rather than a broken setting.
        """
        if sum(self.model_dump().values()) <= 0:
            raise ValueError(
                "At least one scoring weight must be above zero; "
                "otherwise every candidate scores the same."
            )
        return self

    def as_dict(self) -> Dict[str, float]:
        return self.model_dump()

    def total(self) -> float:
        return float(sum(self.as_dict().values()))


class ATSThresholds(BaseModel):
    strong_match: float = Field(default_factory=lambda: _env_float("ATS_T_STRONG", 90.0))
    recommended: float = Field(default_factory=lambda: _env_float("ATS_T_RECOMMENDED", 80.0))
    consider: float = Field(default_factory=lambda: _env_float("ATS_T_CONSIDER", 70.0))


class ATSSettings(BaseModel):
    weights: ATSWeights = Field(default_factory=ATSWeights)
    thresholds: ATSThresholds = Field(default_factory=ATSThresholds)
    # A required skill counts fully; a preferred skill contributes this fraction.
    preferred_skill_credit: float = Field(default_factory=lambda: _env_float("ATS_PREFERRED_CREDIT", 0.4))
    # Fuzzy string ratio above which two skill names are treated as the same skill.
    skill_fuzzy_threshold: int = Field(default_factory=lambda: _env_int("ATS_SKILL_FUZZY", 88))


class StorageSettings(BaseModel):
    database_path: str = Field(default_factory=lambda: _env("DATABASE_PATH", str(BASE_DIR / "data" / "ats.db")))
    cv_directory: str = Field(default_factory=lambda: _env("CV_DIRECTORY", str(BASE_DIR / "cv_uploads")))
    export_directory: str = Field(default_factory=lambda: _env("EXPORT_DIRECTORY", str(BASE_DIR / "exports")))
    log_directory: str = Field(default_factory=lambda: _env("LOG_DIRECTORY", str(BASE_DIR / "logs")))
    # 0 disables automatic deletion. Enforced only when the admin runs retention cleanup.
    retention_days: int = Field(default_factory=lambda: _env_int("RETENTION_DAYS", 0))
    copy_cv_into_store: bool = Field(default_factory=lambda: _env_bool("COPY_CV_INTO_STORE", False))


class OCRSettings(BaseModel):
    enabled: bool = Field(default_factory=lambda: _env_bool("OCR_ENABLED", True))
    engine: str = Field(default_factory=lambda: _env("OCR_ENGINE", "tesseract"))
    language: str = Field(default_factory=lambda: _env("OCR_LANGUAGE", "eng"))
    dpi: int = Field(default_factory=lambda: _env_int("OCR_DPI", 220))
    max_pages: int = Field(default_factory=lambda: _env_int("OCR_MAX_PAGES", 8))
    tesseract_cmd: str = Field(default_factory=lambda: _env("TESSERACT_CMD", ""))
    # Below this many characters a PDF page is considered image-only.
    text_threshold_chars: int = Field(default_factory=lambda: _env_int("OCR_TEXT_THRESHOLD", 120))


class ProcessingSettings(BaseModel):
    # One at a time: on a CPU a second CV only queues behind the first inside the
    # model server, doubling each one's wait. Raise it on a machine with a GPU.
    concurrency: int = Field(default_factory=lambda: _env_int("PROCESSING_CONCURRENCY", 1))
    retry_count: int = Field(default_factory=lambda: _env_int("PROCESSING_RETRY_COUNT", 1))
    generate_summary: bool = Field(default_factory=lambda: _env_bool("PROCESSING_GENERATE_SUMMARY", True))
    # A CV whose extraction trips a check has that section read again, with the
    # model reasoning. It costs one extra call on a doubtful CV and nothing on a
    # sound one; turn it off to make every CV cost exactly one call.
    review_doubtful_sections: bool = Field(
        default_factory=lambda: _env_bool("PROCESSING_REVIEW_DOUBTFUL", True)
    )
    duplicate_similarity_threshold: int = Field(default_factory=lambda: _env_int("DUPLICATE_THRESHOLD", 88))
    max_file_mb: int = Field(default_factory=lambda: _env_int("MAX_FILE_MB", 25))
    allowed_extensions: List[str] = Field(
        default_factory=lambda: [
            e.strip().lower()
            for e in _env(
                "ALLOWED_EXTENSIONS", ".pdf,.docx,.txt,.rtf,.md,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp"
            ).split(",")
            if e.strip()
        ]
    )


class AppSettings(BaseModel):
    app_name: str = "Local ATS - AI CV Screening"
    version: str = "1.0.0"
    extraction_version: str = "v1.0"
    host: str = Field(default_factory=lambda: _env("APP_HOST", "127.0.0.1"))
    # Not 8000: vLLM, ChromaDB and most FastAPI tools already use it (see core/ports.py).
    port: int = Field(default_factory=lambda: _env_int("APP_PORT", 8742))
    log_level: str = Field(default_factory=lambda: _env("LOG_LEVEL", "INFO"))
    log_cv_text: bool = Field(default_factory=lambda: _env_bool("LOG_CV_TEXT", False))

    llm: LLMSettings = Field(default_factory=LLMSettings)
    ats: ATSSettings = Field(default_factory=ATSSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    ocr: OCRSettings = Field(default_factory=OCRSettings)
    processing: ProcessingSettings = Field(default_factory=ProcessingSettings)

    # Candidate workflow statuses. Configurable per requirement 30.
    statuses: List[str] = Field(
        default_factory=lambda: [
            s.strip()
            for s in _env(
                "CANDIDATE_STATUSES", "New,Screening,Shortlisted,Interview,Rejected,On Hold,Selected"
            ).split(",")
            if s.strip()
        ]
    )


_lock = threading.RLock()
_settings: AppSettings | None = None


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


# Written into data/settings.json. A file without it comes from a version that
# saved every field of a Settings section, not only the ones the recruiter changed.
SETTINGS_FORMAT = 2
_FORMAT_KEY = "settings_format"

# Defaults that earlier releases shipped. In an old-format file such a value was
# saved alongside a real change rather than chosen, and it would shadow the
# better default for good: an 8192 context silently cut long CVs short, and a
# 180 s timeout failed nearly every CV on a CPU.
_OLD_DEFAULTS: Dict[str, Dict[str, tuple]] = {
    "llm": {"timeout_seconds": (180, 600, 1800, 3600), "context_length": (8192,)},
    "processing": {"concurrency": (2,)},
}


def _without_old_defaults(stored: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(stored)
    for section, fields in _OLD_DEFAULTS.items():
        values = out.get(section)
        if isinstance(values, dict):
            out[section] = {k: v for k, v in values.items() if v not in fields.get(k, ())}
    return out


def _only_changes(stored: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    """Drop every value equal to its default, so a later, better default applies."""
    out: Dict[str, Any] = {}
    for key, value in stored.items():
        default = defaults.get(key)
        if isinstance(value, dict) and isinstance(default, dict):
            nested = _only_changes(value, default)
            if nested:
                out[key] = nested
        elif key not in defaults or value != default:
            out[key] = value
    return out


def _load_runtime_overrides() -> Dict[str, Any]:
    if not RUNTIME_SETTINGS_FILE.exists():
        return {}
    try:
        stored = json.loads(RUNTIME_SETTINGS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(stored, dict):
        return {}
    if stored.pop(_FORMAT_KEY, None) != SETTINGS_FORMAT:
        stored = _without_old_defaults(stored)
    return stored


def get_settings() -> AppSettings:
    """Return the process-wide settings object (cached)."""
    global _settings
    with _lock:
        if _settings is None:
            defaults = AppSettings().model_dump()
            merged = _deep_merge(defaults, _load_runtime_overrides())
            _settings = AppSettings.model_validate(merged)
            _ensure_directories(_settings)
        return _settings


def update_settings(patch: Dict[str, Any]) -> AppSettings:
    """Apply a partial settings update and persist it to ``data/settings.json``."""
    global _settings
    with _lock:
        current = get_settings().model_dump()
        merged = _deep_merge(current, patch)
        validated = AppSettings.model_validate(merged)

        # The Settings page sends a whole section at a time. Only what differs
        # from the defaults is kept, so fields left alone pick up later defaults.
        wanted = _deep_merge(_load_runtime_overrides(), patch)
        stored = _only_changes(wanted, AppSettings().model_dump())
        # The model's real default is the hardware recommendation, not the
        # built-in fallback, so a chosen model is always kept.
        model = (wanted.get("llm") or {}).get("model")
        if model:
            stored.setdefault("llm", {})["model"] = model
        stored[_FORMAT_KEY] = SETTINGS_FORMAT
        RUNTIME_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        RUNTIME_SETTINGS_FILE.write_text(json.dumps(stored, indent=2), encoding="utf-8")

        _settings = validated
        _ensure_directories(_settings)
        return _settings


def reset_settings_cache() -> None:
    """Drop the cache so the next ``get_settings`` re-reads disk. Used by tests."""
    global _settings
    with _lock:
        _settings = None


def _ensure_directories(settings: AppSettings) -> None:
    for path in (
        Path(settings.storage.database_path).parent,
        Path(settings.storage.cv_directory),
        Path(settings.storage.export_directory),
        Path(settings.storage.log_directory),
    ):
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
