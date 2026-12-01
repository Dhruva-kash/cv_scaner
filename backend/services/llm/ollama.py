"""Ollama adapter.

Ollama's ``/v1`` surface is OpenAI-compatible but only offers ``json_object``.
Its native ``/api/chat`` accepts a full JSON Schema in the ``format`` field,
which constrains decoding properly, so schema-constrained calls are routed
there and everything else stays on the compatible path.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional

import httpx

from backend.core.logging_config import get_logger
from backend.services.llm.base import (
    ChatMessage,
    HealthStatus,
    LLMError,
    LLMResponse,
    LLMUnavailableError,
    StructuredOutputError,
)
from backend.services.llm.json_utils import strip_thinking
from backend.services.llm.openai_compat import OpenAICompatibleProvider

logger = get_logger(__name__)


class OllamaProvider(OpenAICompatibleProvider):
    name = "ollama"
    # The /v1 shim rejects json_schema; the native endpoint handles schemas instead.
    supports_response_format_schema = False

    @property
    def native_root(self) -> str:
        """Base URL with the OpenAI compatibility suffix removed."""
        base = self.settings.base_url
        for suffix in ("/v1", "/v1/"):
            if base.endswith(suffix):
                return base[: -len(suffix)]
        return base

    def _native_options(self) -> Dict[str, Any]:
        options: Dict[str, Any] = {
            "temperature": self.settings.temperature,
            "num_predict": self.settings.max_output_tokens,
        }
        if self.settings.top_p is not None:
            options["top_p"] = self.settings.top_p
        if self.settings.context_length:
            options["num_ctx"] = self.settings.context_length
        return options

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
        if not self.settings.use_json_schema:
            return super().generate_structured(
                messages,
                json_schema=json_schema,
                schema_name=schema_name,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        started = time.perf_counter()
        data = self._native_chat(messages, temperature, max_tokens, json_schema, think=think)
        if data is None:
            # Older Ollama builds do not accept a schema object in `format`.
            return super().generate_structured(
                messages,
                json_schema=json_schema,
                schema_name=schema_name,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        return self._native_response(data, started, used_schema=True)

    def generate(
        self,
        messages: List[ChatMessage],
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stop: Optional[List[str]] = None,
    ) -> LLMResponse:
        # The native endpoint is the one that can switch thinking off; through
        # /v1 a Qwen3 model can spend a short summary's whole budget thinking.
        if stop:
            return super().generate(messages, temperature=temperature, max_tokens=max_tokens, stop=stop)
        started = time.perf_counter()
        data = self._native_chat(messages, temperature, max_tokens)
        if data is None:
            return super().generate(messages, temperature=temperature, max_tokens=max_tokens)
        return self._native_response(data, started, used_schema=False)

    def _native_chat(
        self,
        messages: List[ChatMessage],
        temperature: Optional[float],
        max_tokens: Optional[int],
        json_schema: Optional[Dict[str, Any]] = None,
        think: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """POST /api/chat. Returns ``None`` when this Ollama rejects the request."""
        options = self._native_options()
        if temperature is not None:
            options["temperature"] = temperature
        if max_tokens is not None:
            options["num_predict"] = max_tokens

        payload: Dict[str, Any] = {
            "model": self.settings.model,
            "messages": [m.as_dict() for m in messages],
            "stream": False,
            # Qwen3 reasons at length before answering unless told not to, which
            # multiplies the time per CV, so it is off for ordinary extraction
            # and switched on only for a second look at a CV that came back
            # doubtful. Models that cannot think ignore it.
            "think": bool(think),
            # Loading this model takes close to two minutes on a CPU, and
            # Ollama drops it after five idle minutes by default - long enough
            # to expire between one CV and the next while a recruiter reads the
            # first result. Half an hour keeps a batch on one load.
            "keep_alive": "30m",
            "options": options,
        }
        if json_schema is not None:
            payload["format"] = json_schema

        url = f"{self.native_root}/api/chat"
        try:
            response = self._client.post(url, json=payload)
        except httpx.ConnectError as exc:
            raise LLMUnavailableError(
                f"Cannot reach Ollama at {self.native_root}. Is 'ollama serve' running? ({exc})"
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMUnavailableError(
                f"Ollama did not respond within {self.settings.timeout_seconds}s. "
                "A large model on CPU may need a longer timeout."
            ) from exc
        except httpx.HTTPError as exc:
            # The connection broke part-way; the next attempt opens a fresh one.
            raise LLMUnavailableError(f"The connection to Ollama broke mid-request ({exc}).") from exc

        if response.status_code >= 400:
            logger.info("Native Ollama call failed (HTTP %s). Falling back to /v1.", response.status_code)
            logger.debug("Ollama detail: %s", response.text[:300])
            return None

        try:
            return response.json()
        except json.JSONDecodeError as exc:
            raise StructuredOutputError("Ollama returned a non-JSON body") from exc

    def _native_response(self, data: Dict[str, Any], started: float, used_schema: bool) -> LLMResponse:
        text = (data.get("message") or {}).get("content", "")
        if self.settings.strip_thinking_tags:
            text = strip_thinking(text)

        return LLMResponse(
            text=text,
            model=data.get("model", self.settings.model),
            raw=data,
            prompt_tokens=data.get("prompt_eval_count"),
            completion_tokens=data.get("eval_count"),
            duration_ms=int((time.perf_counter() - started) * 1000),
            used_json_schema=used_schema,
            truncated=data.get("done_reason") == "length",
        )

    def health_check(self) -> HealthStatus:
        status = super().health_check()
        status.provider = self.name
        status.supports_json_schema = self.settings.use_json_schema
        if status.available and status.model_present is False:
            status.detail += f" {self._how_to_get_a_model()}"
        return status

    def _how_to_get_a_model(self) -> str:
        """What to do next, which depends on whether this model is still offered."""
        from backend.core.hardware import MODEL_CATALOGUE

        configured = (self.settings.model or "").strip().lower()
        if any(entry["id"].lower() == configured for entry in MODEL_CATALOGUE):
            return f"Download it on the Settings page, or run: ollama pull {self.settings.model}"
        # A model this application no longer offers, or a name typed by hand.
        return "Download one on the Settings page, under AI model."

    def list_local_models(self) -> List[Dict[str, Any]]:
        """Return installed models with size, for the Settings page picker."""
        try:
            response = self._client.get(f"{self.native_root}/api/tags", timeout=10.0)
            response.raise_for_status()
            # Ollama answers {"models": null} when nothing is installed.
            models = response.json().get("models")
            return models if isinstance(models, list) else []
        except (httpx.HTTPError, json.JSONDecodeError, AttributeError):
            return []

    def server_version(self) -> Optional[str]:
        """Ollama's version string, or ``None`` when the server is not Ollama."""
        try:
            response = self._client.get(f"{self.native_root}/api/version", timeout=5.0)
            return response.json().get("version") if response.status_code == 200 else None
        except (httpx.HTTPError, json.JSONDecodeError, AttributeError):
            return None

    def pull_model(
        self, model: str, on_progress: Optional[Callable[[Dict[str, Any]], None]] = None
    ) -> None:
        """Download a model from Ollama's registry, reporting progress as it streams.

        A non-streaming pull sends nothing until the download is complete, so a
        multi-gigabyte model outlived any request timeout, and when the request
        was dropped Ollama cancelled the download. Streaming keeps the connection
        busy, and a pause of ten minutes with no progress is treated as a failure.
        """
        timeout = httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0)
        succeeded = False
        try:
            with self._client.stream(
                "POST",
                f"{self.native_root}/api/pull",
                json={"model": model, "name": model, "stream": True},
                timeout=timeout,
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    raise LLMError(_error_text(response.text) or f"Ollama returned HTTP {response.status_code}.")
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event.get("error"):
                        raise LLMError(str(event["error"]))
                    succeeded = succeeded or event.get("status") == "success"
                    if on_progress is not None:
                        on_progress(event)
        except httpx.ConnectError as exc:
            raise LLMUnavailableError(f"Cannot reach Ollama at {self.native_root}. ({exc})") from exc
        except httpx.TimeoutException as exc:
            raise LLMUnavailableError(
                "Ollama sent no progress for ten minutes, so the download was stopped. "
                "Check the internet connection and try again; it resumes where it left off."
            ) from exc
        if not succeeded:
            raise LLMError("The download ended before Ollama reported it complete. Try again; it resumes.")


def _error_text(body: str) -> str:
    """Ollama's own error message from a JSON error body."""
    try:
        return str(json.loads(body).get("error") or "")
    except (json.JSONDecodeError, AttributeError):
        return body.strip()[:300]
