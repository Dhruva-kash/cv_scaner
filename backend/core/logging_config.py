"""Logging setup.

Privacy rule (requirement 45): CV body text is never written to the normal log
stream. ``redact`` truncates and strips anything that looks like contact detail
so an accidental log of a document fragment does not leak a candidate's PII.
"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from backend.core.config import get_settings

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")

_configured = False


def configure_logging() -> None:
    """Attach console + rotating file handlers exactly once."""
    global _configured
    if _configured:
        return

    settings = get_settings()
    log_dir = Path(settings.storage.log_directory)
    log_dir.mkdir(parents=True, exist_ok=True)

    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)-28s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_dir / "app.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    # Third-party chatter that would otherwise drown the processing log.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("multipart").setLevel(logging.WARNING)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)


def redact(text: str | None, limit: int = 160) -> str:
    """Return a log-safe fragment of document text.

    Returns a length-only placeholder unless ``LOG_CV_TEXT`` is explicitly on.
    """
    if not text:
        return "<empty>"
    if not get_settings().log_cv_text:
        return f"<{len(text)} chars redacted>"
    cleaned = _EMAIL_RE.sub("<email>", text)
    cleaned = _PHONE_RE.sub("<phone>", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit] + ("..." if len(cleaned) > limit else "")
