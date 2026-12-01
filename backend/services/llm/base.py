"""Provider-agnostic LLM interface (requirement 51).

Every adapter speaks the same three methods, so swapping Ollama for vLLM is a
settings change rather than a code change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class LLMError(RuntimeError):
    """Transport or protocol failure talking to the inference server."""


class LLMUnavailableError(LLMError):
    """The server could not be reached at all."""


class StructuredOutputError(LLMError):
    """The model replied but the payload was not usable JSON."""


@dataclass
class ChatMessage:
    role: str
    content: str

    def as_dict(self) -> Dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass
class LLMResponse:
    text: str
    model: str
    raw: Dict[str, Any] = field(default_factory=dict)
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    duration_ms: Optional[int] = None
    used_json_schema: bool = False
    # The reply stopped at the output-token limit, so its end is missing.
    truncated: bool = False


@dataclass
class HealthStatus:
    available: bool
    provider: str
    base_url: str
    model: str
    detail: str = ""
    models_available: List[str] = field(default_factory=list)
    model_present: Optional[bool] = None
    latency_ms: Optional[int] = None
    supports_json_schema: bool = False


class LocalLLMProvider(ABC):
    """Contract every inference adapter implements."""

    name: str = "base"

    @abstractmethod
    def generate(
        self,
        messages: List[ChatMessage],
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stop: Optional[List[str]] = None,
    ) -> LLMResponse:
        """Free-form completion."""

    @abstractmethod
    def generate_structured(
        self,
        messages: List[ChatMessage],
        *,
        json_schema: Dict[str, Any],
        schema_name: str = "response",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        think: bool = False,
    ) -> LLMResponse:
        """Completion constrained to ``json_schema`` where the backend supports it."""

    @abstractmethod
    def health_check(self) -> HealthStatus:
        """Report reachability and whether the configured model is loaded."""

    def close(self) -> None:  # pragma: no cover - adapters override when needed
        return None
