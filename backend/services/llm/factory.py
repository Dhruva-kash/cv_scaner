"""Provider selection and the schema-validated call wrapper.

``structured_call`` is the single entry point the rest of the application uses
for anything that must come back as validated data. It implements the pipeline
from requirement 43: constrained generation, JSON recovery, schema validation,
one controlled repair round trip, then failure of that item alone.
"""
from __future__ import annotations

import json
import threading
from typing import Any, Dict, List, Optional, Type, TypeVar

from pydantic import BaseModel, ValidationError

from backend.core.config import LLMSettings, get_settings
from backend.core.logging_config import get_logger
from backend.services.llm.base import (
    ChatMessage,
    HealthStatus,
    LLMError,
    LLMResponse,
    LocalLLMProvider,
    StructuredOutputError,
)
from backend.services.llm.json_utils import coerce_to_schema_shape, extract_json
from backend.services.llm.ollama import OllamaProvider
from backend.services.llm.openai_compat import (
    LlamaCppProvider,
    LMStudioProvider,
    OpenAICompatibleProvider,
    VLLMProvider,
)

logger = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

PROVIDERS: Dict[str, Type[OpenAICompatibleProvider]] = {
    "ollama": OllamaProvider,
    "lmstudio": LMStudioProvider,
    "lm_studio": LMStudioProvider,
    "vllm": VLLMProvider,
    "llamacpp": LlamaCppProvider,
    "llama.cpp": LlamaCppProvider,
    "openai-compatible": OpenAICompatibleProvider,
    "openai_compatible": OpenAICompatibleProvider,
    "custom": OpenAICompatibleProvider,
}

_lock = threading.Lock()
_cached_provider: Optional[LocalLLMProvider] = None
_cached_signature: Optional[tuple] = None


def _signature(settings: LLMSettings) -> tuple:
    return (
        settings.provider, settings.base_url, settings.model, settings.api_key,
        settings.timeout_seconds, settings.use_json_schema, settings.temperature,
        settings.max_output_tokens, settings.context_length, settings.top_p,
    )


def build_provider(settings: Optional[LLMSettings] = None) -> LocalLLMProvider:
    """Construct a provider without touching the process-wide cache."""
    settings = settings or get_settings().llm
    provider_cls = PROVIDERS.get(settings.provider.strip().lower())
    if provider_cls is None:
        logger.warning(
            "Unknown provider %r; using the generic OpenAI-compatible adapter.", settings.provider
        )
        provider_cls = OpenAICompatibleProvider
    return provider_cls(settings)


def get_provider() -> LocalLLMProvider:
    """Return the shared provider, rebuilding it when settings change."""
    global _cached_provider, _cached_signature
    settings = get_settings().llm
    signature = _signature(settings)
    with _lock:
        if _cached_provider is None or _cached_signature != signature:
            _retire(_cached_provider)
            _cached_provider = build_provider(settings)
            _cached_signature = signature
            logger.info(
                "LLM provider ready: %s -> %s (model %s)",
                _cached_provider.name, settings.base_url, settings.model,
            )
        return _cached_provider


def _retire(provider: Optional[LocalLLMProvider]) -> None:
    """Let go of a provider without closing its connections.

    Closing it here shut the socket of any request already in flight: saving
    the Settings page while a CV was being read failed that CV with
    "WinError 10038 ... not a socket". The last request holds the connection
    open and it is released when that request ends.
    """
    if provider is not None:
        logger.info("Replacing the %s connection; work already in flight finishes on the old one.", provider.name)


def abort_in_flight() -> str:
    """Stop any model call running right now, by closing its connection.

    The model server stops generating as soon as the client goes away, which is
    the only way to end a call with minutes left to run. The next call builds a
    fresh connection, so the provider stays usable. Returns the name of the
    provider that was stopped, or "" when nothing was running.
    """
    global _cached_provider, _cached_signature
    with _lock:
        provider, _cached_provider, _cached_signature = _cached_provider, None, None
    if provider is None:
        return ""
    try:
        provider.close()
    except Exception as exc:  # noqa: BLE001 - stopping must not raise
        logger.info("Closing the %s connection raised %s", provider.name, exc)
    logger.info("Stopped the model call in progress on the %s connection.", provider.name)
    return provider.name


def reset_provider() -> None:
    global _cached_provider, _cached_signature
    with _lock:
        _retire(_cached_provider)
        _cached_provider = None
        _cached_signature = None


def health_check() -> HealthStatus:
    return get_provider().health_check()


class StructuredCallResult(BaseModel):
    """Outcome of one validated LLM call, including how hard it was to get."""

    model_config = {"arbitrary_types_allowed": True}

    data: Any
    attempts: int
    used_json_schema: bool
    model: str
    duration_ms: int
    repaired: bool = False
    warnings: List[str] = []


def structured_call(
    messages: List[ChatMessage],
    schema_model: Type[T],
    json_schema: Dict[str, Any],
    *,
    schema_name: str = "response",
    provider: Optional[LocalLLMProvider] = None,
    max_attempts: Optional[int] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    think: bool = False,
) -> StructuredCallResult:
    """Call the model and return a validated ``schema_model`` instance.

    Raises ``StructuredOutputError`` only after every attempt has failed, so the
    caller can fail one CV and continue the batch.
    """
    provider = provider or get_provider()
    settings = get_settings().llm
    attempts_allowed = max_attempts if max_attempts is not None else max(1, settings.max_retries + 1)

    conversation = list(messages)
    warnings: List[str] = []
    last_error: str = ""
    total_ms = 0
    repaired = False
    used_schema = False
    model_name = settings.model
    budget = max_tokens

    for attempt in range(1, attempts_allowed + 1):
        try:
            response: LLMResponse = provider.generate_structured(
                conversation,
                json_schema=json_schema,
                schema_name=schema_name,
                temperature=temperature,
                max_tokens=budget,
                think=think,
            )
        except LLMError as exc:
            # Transport failures are not recoverable by rephrasing the prompt.
            raise StructuredOutputError(str(exc)) from exc

        total_ms += response.duration_ms or 0
        used_schema = response.used_json_schema
        model_name = response.model

        if response.truncated:
            # A reply cut off at the token limit can still be salvaged into valid
            # JSON, silently missing the entries it never reached (for a CV, the
            # older roles). Ask again with more room when the context allows it.
            limit = budget or settings.max_output_tokens
            bigger = _larger_budget(limit, conversation, settings)
            if bigger and attempt < attempts_allowed:
                logger.warning(
                    "Attempt %d/%d: the reply hit the %d-token output limit; retrying with %d.",
                    attempt, attempts_allowed, limit, bigger,
                )
                budget = bigger
                continue
            cut_off = (
                f"The model's reply was cut off at the {limit}-token output limit, so entries near "
                "the end of the CV may be missing. Raise the maximum output tokens in Settings."
            )
            if cut_off not in warnings:
                warnings.append(cut_off)

        try:
            payload = coerce_to_schema_shape(extract_json(response.text))
        except ValueError as exc:
            last_error = str(exc)
            logger.warning("Attempt %d/%d: %s", attempt, attempts_allowed, last_error)
            if attempt < attempts_allowed:
                conversation = _repair_conversation(messages, response.text, last_error, json_schema)
                repaired = True
                continue
            break

        try:
            validated = schema_model.model_validate(payload)
        except ValidationError as exc:
            last_error = _summarise_validation_error(exc)
            logger.warning("Attempt %d/%d schema validation failed: %s", attempt, attempts_allowed, last_error)
            if attempt < attempts_allowed:
                conversation = _repair_conversation(
                    messages, json.dumps(payload)[:3000], last_error, json_schema
                )
                repaired = True
                continue
            break

        if repaired:
            warnings.append(f"Output needed {attempt} attempts before it validated.")
        return StructuredCallResult(
            data=validated,
            attempts=attempt,
            used_json_schema=used_schema,
            model=model_name,
            duration_ms=total_ms,
            repaired=repaired,
            warnings=warnings,
        )

    raise StructuredOutputError(
        f"Model returned invalid structured output after {attempts_allowed} attempts. Last error: {last_error}"
    )


def _larger_budget(current: int, messages: List[ChatMessage], settings: LLMSettings) -> Optional[int]:
    """Twice the output budget, capped by what the context window leaves free."""
    prompt_tokens = sum(len(m.content) for m in messages) // 3
    room = settings.context_length - prompt_tokens - 256
    bigger = min(current * 2, room)
    return bigger if bigger > current else None


def _summarise_validation_error(exc: ValidationError, limit: int = 4) -> str:
    parts: List[str] = []
    for error in exc.errors()[:limit]:
        location = ".".join(str(p) for p in error.get("loc", ())) or "<root>"
        parts.append(f"{location}: {error.get('msg', 'invalid')}")
    remaining = len(exc.errors()) - limit
    if remaining > 0:
        parts.append(f"and {remaining} more")
    return "; ".join(parts)


def _repair_conversation(
    original: List[ChatMessage], bad_output: str, error: str, json_schema: Dict[str, Any]
) -> List[ChatMessage]:
    """Build a follow-up asking the model to fix its own output.

    The original user content is kept so the model still sees the source
    document; only the correction instruction is appended.
    """
    repair_instruction = (
        "Your previous reply could not be used.\n"
        f"Problem: {error}\n\n"
        "Return ONLY a single valid JSON object matching this schema. "
        "No explanation, no markdown fence, no commentary.\n"
        "Use null for anything the document does not state. Do not invent values.\n\n"
        f"Schema:\n{json.dumps(json_schema, indent=None)[:4000]}"
    )
    return [
        *original,
        ChatMessage(role="assistant", content=bad_output[:2000]),
        ChatMessage(role="user", content=repair_instruction),
    ]
