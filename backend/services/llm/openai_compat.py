"""Adapter for any OpenAI-compatible chat-completions endpoint.

Verified against Ollama, LM Studio, vLLM and llama.cpp's server. Structured
output is negotiated per backend because each exposes it differently:

  vLLM / LM Studio  ->  response_format json_schema
  Ollama            ->  the native /api/chat "format" field carrying the schema
  llama.cpp         ->  response_format json_object (schema in the prompt only)
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

import httpx

from backend.core.config import LLMSettings, get_settings
from backend.core.logging_config import get_logger
from backend.services.llm.base import (
    ChatMessage,
    HealthStatus,
    LLMResponse,
    LLMUnavailableError,
    LocalLLMProvider,
    StructuredOutputError,
)
from backend.services.llm.json_utils import strip_thinking

logger = get_logger(__name__)


class OpenAICompatibleProvider(LocalLLMProvider):
    """Talks the OpenAI chat-completions dialect over plain HTTP."""

    name = "openai-compatible"
    supports_response_format_schema = True
    supports_response_format_object = True

    def __init__(self, settings: Optional[LLMSettings] = None) -> None:
        self.settings = settings or get_settings().llm
        self._client = httpx.Client(
            timeout=httpx.Timeout(self.settings.timeout_seconds, connect=10.0),
            headers={
                "Authorization": f"Bearer {self.settings.api_key or 'local'}",
                "Content-Type": "application/json",
            },
            # A local server needs no proxy; an inherited proxy env var would
            # otherwise route candidate data off the machine.
            trust_env=False,
        )

    # -- HTTP ---------------------------------------------------------------

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.settings.base_url}{path}"
        try:
            response = self._client.post(url, json=payload)
        except httpx.ConnectError as exc:
            raise LLMUnavailableError(
                f"Cannot reach the local inference server at {self.settings.base_url}. "
                f"Start it, or update the base URL on the Settings page. ({exc})"
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMUnavailableError(
                f"The model did not respond within {self.settings.timeout_seconds}s. "
                "Raise the timeout or choose a smaller model."
            ) from exc
        except httpx.HTTPError as exc:
            # The connection broke part-way; the next attempt opens a fresh one.
            raise LLMUnavailableError(
                f"The connection to the model server broke mid-request ({exc})."
            ) from exc

        if response.status_code >= 400:
            detail = response.text[:400]
            raise StructuredOutputError(
                f"Inference server returned HTTP {response.status_code}: {detail}"
            )
        try:
            return response.json()
        except json.JSONDecodeError as exc:
            raise StructuredOutputError("Inference server returned a non-JSON body") from exc

    def _body(
        self,
        messages: List[ChatMessage],
        temperature: Optional[float],
        max_tokens: Optional[int],
        stop: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "model": self.settings.model,
            "messages": [m.as_dict() for m in _without_thinking(messages, self.settings.model)],
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.settings.max_output_tokens,
            "stream": False,
        }
        if self.settings.top_p is not None:
            body["top_p"] = self.settings.top_p
        if stop:
            body["stop"] = stop
        return body

    @staticmethod
    def _read_choice(data: Dict[str, Any]) -> str:
        choices = data.get("choices") or []
        if not choices:
            raise StructuredOutputError("Inference server returned no choices")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if content is None:
            content = choices[0].get("text", "")
        # Some servers return content as a list of typed parts.
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        return content or ""

    def _to_response(
        self, data: Dict[str, Any], started: float, used_schema: bool
    ) -> LLMResponse:
        text = self._read_choice(data)
        if self.settings.strip_thinking_tags:
            text = strip_thinking(text)
        usage = data.get("usage") or {}
        choices = data.get("choices") or [{}]
        return LLMResponse(
            text=text,
            model=data.get("model", self.settings.model),
            raw=data,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            duration_ms=int((time.perf_counter() - started) * 1000),
            used_json_schema=used_schema,
            truncated=choices[0].get("finish_reason") == "length",
        )

    # -- LocalLLMProvider ---------------------------------------------------

    def generate(
        self,
        messages: List[ChatMessage],
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stop: Optional[List[str]] = None,
    ) -> LLMResponse:
        started = time.perf_counter()
        data = self._post("/chat/completions", self._body(messages, temperature, max_tokens, stop))
        return self._to_response(data, started, used_schema=False)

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
        # Reasoning is an Ollama-native switch; this protocol has none, so a
        # server reached this way reasons however it is configured to.
        started = time.perf_counter()
        body = self._body(messages, temperature, max_tokens)
        used_schema = False

        if self.settings.use_json_schema and self.supports_response_format_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": json_schema, "strict": True},
            }
            used_schema = True

        try:
            data = self._post("/chat/completions", body)
        except StructuredOutputError as exc:
            # Servers that do not implement json_schema reject the request
            # outright. Retry once in plain JSON mode; the prompt already
            # carries the schema, and validation still gates the result.
            if not used_schema:
                raise
            logger.info(
                "Server rejected json_schema response_format (%s). Falling back to json_object.",
                str(exc)[:120],
            )
            body.pop("response_format", None)
            if self.supports_response_format_object:
                body["response_format"] = {"type": "json_object"}
            data = self._post("/chat/completions", body)
            used_schema = False

        return self._to_response(data, started, used_schema)

    def health_check(self) -> HealthStatus:
        started = time.perf_counter()
        try:
            response = self._client.get(f"{self.settings.base_url}/models", timeout=10.0)
        except httpx.HTTPError as exc:
            return HealthStatus(
                available=False,
                provider=self.name,
                base_url=self.settings.base_url,
                model=self.settings.model,
                detail=f"Cannot reach {self.settings.base_url}: {exc}",
            )

        if response.status_code >= 400:
            return HealthStatus(
                available=False,
                provider=self.name,
                base_url=self.settings.base_url,
                model=self.settings.model,
                detail=f"HTTP {response.status_code} from /models",
            )

        try:
            payload = response.json()
        except json.JSONDecodeError:
            payload = {}
        # A server with no models installed answers {"data": null}, so a missing
        # list and a null one must both read as "no models" rather than raising.
        rows = payload.get("data") if isinstance(payload, dict) else None
        models = (
            [m.get("id", "") for m in rows if isinstance(m, dict)] if isinstance(rows, list) else []
        )

        configured = self.settings.model
        # Ollama reports "qwen3:14b"; a user may have typed "qwen3".
        present = any(
            m == configured or m.startswith(f"{configured}:") or configured.startswith(f"{m}:")
            for m in models
        )
        detail = "Connected." if present else (
            f"Server is reachable but '{configured}' is not among the loaded models."
            if models else "Server is reachable but reports no models."
        )
        return HealthStatus(
            available=True,
            provider=self.name,
            base_url=self.settings.base_url,
            model=configured,
            detail=detail,
            models_available=sorted(models),
            model_present=present,
            latency_ms=int((time.perf_counter() - started) * 1000),
            supports_json_schema=self.supports_response_format_schema and self.settings.use_json_schema,
        )

    def close(self) -> None:
        self._client.close()


def _without_thinking(messages: List[ChatMessage], model: str) -> List[ChatMessage]:
    """Append Qwen3's /no_think switch for hybrid Qwen3 models.

    They reason at length before answering by default, which multiplies the time
    per CV and can use up a short reply's whole token budget. The instruct and
    thinking-only builds have no such switch and are left alone.
    """
    name = model.lower()
    hybrid_qwen3 = name.startswith("qwen3") and "instruct" not in name and "thinking" not in name
    if not hybrid_qwen3 or not messages or messages[-1].role != "user":
        return list(messages)
    last = messages[-1]
    if last.content.rstrip().endswith("/no_think"):
        return list(messages)
    return [*messages[:-1], ChatMessage(role="user", content=f"{last.content}\n/no_think")]


class LMStudioProvider(OpenAICompatibleProvider):
    """LM Studio implements the json_schema response format."""

    name = "lmstudio"


class VLLMProvider(OpenAICompatibleProvider):
    """vLLM supports guided decoding through the same response_format field."""

    name = "vllm"


class LlamaCppProvider(OpenAICompatibleProvider):
    """llama.cpp's server offers json_object but not full json_schema."""

    name = "llamacpp"
    supports_response_format_schema = False
