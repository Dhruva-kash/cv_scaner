"""Stage 2: ask the model for structured facts.

The reply is validated against the CV schema here. Every number the recruiter
sees is computed later in Python; the model's own ``total_experience_years`` is
kept only as a claim for the data-quality check.
"""
from __future__ import annotations

from typing import Any, Dict, Tuple

from backend.core.config import get_settings
from backend.core.logging_config import get_logger, redact
from backend.prompts import cv_extraction as cv_prompt
from backend.schemas.cv import CVExtraction, CV_JSON_SCHEMA
from backend.services.extraction.outcomes import ExtractionError
from backend.services.extraction.review import review_extraction
from backend.services.llm.base import LLMError
from backend.services.llm.factory import structured_call

logger = get_logger(__name__)


def input_char_budget(settings: Any) -> int:
    """Characters of CV text that fit the context window beside the prompt and the reply.

    Assumes about three characters per token, which is conservative for CV text,
    and about 1,000 tokens of instructions. Past this the model server drops
    part of the input without saying so, so the text is cut here instead, where
    a warning can be recorded.
    """
    room_tokens = settings.context_length - settings.max_output_tokens - 1000
    return max(2000, min(settings.max_input_chars, room_tokens * 3))


def extract_structured(text: str, filename: str) -> Tuple[CVExtraction, Dict[str, Any]]:
    """Send CV text to the local model and return validated facts."""
    settings = get_settings().llm
    budget = input_char_budget(settings)
    truncated = text[:budget]
    truncated_note = len(text) > budget

    logger.debug("Extracting %s (%s)", filename, redact(truncated))

    try:
        result = structured_call(
            cv_prompt.build_messages(truncated, filename),
            CVExtraction,
            CV_JSON_SCHEMA,
            schema_name="cv_extraction",
        )
    except LLMError as exc:
        raise ExtractionError(str(exc), stage="llm") from exc

    extraction: CVExtraction = result.data
    if not extraction.has_minimum_content():
        raise ExtractionError(
            "The model returned a valid but empty result: no name, contact, employment, education or skills.",
            stage="validate",
        )

    # A section that came back doubtful - no roles under an experience heading,
    # roles without dates, a missing education section - is read again on its
    # own, with reasoning on. A CV that looks sound costs one call, as before.
    extraction, review_notes = review_extraction(extraction, truncated, filename)

    meta = {
        "model": result.model,
        "attempts": result.attempts,
        "duration_ms": result.duration_ms,
        "used_json_schema": result.used_json_schema,
        "repaired": result.repaired,
        "warnings": list(result.warnings) + review_notes,
        "reviewed_sections": len(review_notes),
    }
    if truncated_note:
        meta["warnings"].append(
            f"CV text was truncated to {budget} characters for the model's context window; "
            "roles listed after that point are missing. Raise the context length in Settings to include them."
        )
    # A list that comes back exactly full was probably cut short, and what was
    # cut is invisible on the profile unless it is said out loud.
    for field, what, consequence in (
        ("experience", "roles", "the others are not counted in total experience"),
        ("education", "qualifications", "the others are missing from the profile"),
        ("certifications", "certifications", "the others are missing from the profile"),
    ):
        cap = CV_JSON_SCHEMA["properties"][field]["maxItems"]
        if len(getattr(extraction, field)) >= cap:
            meta["warnings"].append(
                f"The model returned the maximum of {cap} {what}. If the CV lists more, "
                f"{consequence}; check this section against the CV."
            )
    return extraction, meta
