"""Stage 1: read the document.

The file is parsed by whichever parser suits it, and anything
instruction-shaped in the text is defanged before a model ever sees it.
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

from backend.core.logging_config import get_logger
from backend.core.security import neutralise_injection
from backend.services.cv_parser.base import ParseResult, ParserError
from backend.services.cv_parser.dispatcher import parse_file
from backend.services.extraction.outcomes import ExtractionError

logger = get_logger(__name__)


def load_document(path: Path) -> Tuple[ParseResult, str, List[str]]:
    """Parse a file and defang any instruction-shaped content it carries."""
    try:
        parsed = parse_file(path)
    except ParserError as exc:
        raise ExtractionError(str(exc), stage="parse") from exc
    except Exception as exc:
        raise ExtractionError(f"Unexpected parser failure: {exc}", stage="parse") from exc

    if not parsed.is_usable:
        detail = "; ".join(parsed.warnings) if parsed.warnings else ""
        raise ExtractionError(
            f"Only {parsed.char_count} characters of text could be read from this file. "
            f"It may be a scan needing OCR, or an empty document. {detail}".strip(),
            stage="parse",
        )

    safe_text, injection_flags = neutralise_injection(parsed.text)
    if injection_flags:
        logger.warning(
            "%s contains instruction-like content; it was neutralised before the model saw it (%d pattern(s)).",
            path.name,
            len(injection_flags),
        )
    return parsed, safe_text, injection_flags
