"""Recovering JSON from imperfect local-model output.

Small quantised models wrap JSON in prose, emit reasoning blocks, use single
quotes, or trail a comma. These helpers salvage a parseable object before the
pipeline spends another LLM call on a repair round trip.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

# Reasoning traces emitted by Qwen3 and similar models.
_THINK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.S | re.I)
_UNCLOSED_THINK_RE = re.compile(r"<think\b[^>]*>.*", re.S | re.I)
_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_DOUBLE_COMMA_RE = re.compile(r",(\s*,)+")
# Python/JS literals a model may substitute for JSON keywords.
_PY_LITERAL_RE = re.compile(r"(?<![\"\w])(None|True|False|NaN|Infinity|-Infinity|undefined)(?![\"\w])")
_LITERAL_MAP = {
    "None": "null", "True": "true", "False": "false",
    "NaN": "null", "Infinity": "null", "-Infinity": "null", "undefined": "null",
}


def strip_thinking(text: str) -> str:
    """Remove chain-of-thought blocks so only the answer remains."""
    if not text:
        return ""
    cleaned = _THINK_RE.sub("", text)
    # A truncated response can leave <think> open with no closing tag.
    if "<think" in cleaned.lower() and "</think" not in cleaned.lower():
        cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)
    return cleaned.strip()


def _find_balanced_object(text: str) -> Optional[str]:
    """Return the first balanced ``{...}`` block, ignoring braces inside strings."""
    start = text.find("{")
    if start == -1:
        return None

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    # Unterminated: hand back the remainder so the repair pass can try to close it.
    return text[start:]


def _close_unterminated(fragment: str) -> str:
    """Append the brackets needed to balance a truncated JSON object."""
    stack: list[str] = []
    in_string = False
    escaped = False
    for char in fragment:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]" and stack:
            stack.pop()

    repaired = fragment
    if in_string:
        repaired += '"'
    # Drop a dangling key or comma left by the truncation before closing.
    repaired = re.sub(r",\s*$", "", repaired.rstrip())
    repaired = re.sub(r'"[^"]*"\s*:\s*$', "", repaired.rstrip()).rstrip().rstrip(",")
    for opener in reversed(stack):
        repaired += "}" if opener == "{" else "]"
    return repaired


def extract_json(text: str, *, strip_think: bool = True) -> Dict[str, Any]:
    """Parse a JSON object out of raw model output.

    Raises ``ValueError`` when nothing parseable can be recovered.
    """
    if not text or not text.strip():
        raise ValueError("Model returned an empty response")

    working = strip_thinking(text) if strip_think else text

    candidates: list[str] = []
    fenced = _FENCE_RE.findall(working)
    candidates.extend(block.strip() for block in fenced if block.strip())
    candidates.append(working.strip())
    balanced = _find_balanced_object(working)
    if balanced:
        candidates.append(balanced)

    for candidate in candidates:
        parsed = _try_parse(candidate)
        if parsed is not None:
            return parsed

    # Last resort: repair the balanced fragment.
    if balanced:
        parsed = _try_parse(_close_unterminated(balanced))
        if parsed is not None:
            return parsed

    preview = working[:200].replace("\n", " ")
    raise ValueError(f"No JSON object found in model output. Starts with: {preview!r}")


def _try_parse(candidate: str) -> Optional[Dict[str, Any]]:
    if not candidate:
        return None
    for attempt in (candidate, _repair(candidate), _close_unterminated(_repair(candidate))):
        try:
            parsed = json.loads(attempt)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
        # Some models wrap the object in a single-element array.
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            return parsed[0]
    return None


def _repair(text: str) -> str:
    """Apply conservative textual fixes that do not change well-formed JSON."""
    repaired = text.strip()
    repaired = repaired.replace("“", '"').replace("”", '"')
    repaired = repaired.replace("‘", "'").replace("’", "'")
    repaired = _PY_LITERAL_RE.sub(lambda m: _LITERAL_MAP[m.group(1)], repaired)
    repaired = _DOUBLE_COMMA_RE.sub(",", repaired)
    repaired = _TRAILING_COMMA_RE.sub(r"\1", repaired)
    return repaired


def coerce_to_schema_shape(data: Any) -> Dict[str, Any]:
    """Unwrap the single-key envelopes models sometimes add around the payload."""
    if not isinstance(data, dict):
        return {}
    if len(data) == 1:
        key = next(iter(data))
        value = data[key]
        if isinstance(value, dict) and key.lower() in {
            "result", "output", "response", "data", "json", "extraction", "candidate_data", "cv",
        }:
            return value
    return data
