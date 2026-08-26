"""Universal LLM provider — routes to any backend via litellm.

Switch models by changing environment variables alone (LLM_MODEL, LLM_API_KEY, etc.).
No code changes required. Supports OpenAI, Azure OpenAI, Anthropic, Ollama,
Kiro gateway, or any OpenAI-compatible endpoint.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from backend.app.core.logging import get_logger
from backend.app.core.observability import emit_event, sanitize_error, start_timer
from backend.app.llm.provider import StructuredOutputT

_log = get_logger(component="llm.universal")

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL)

# Providers that support native JSON schema structured output via response_format.
_NATIVE_STRUCTURED_PREFIXES = frozenset(
    {"openai/", "azure/", "gemini/", "google/", "vertex_ai/", "deepseek/", "together_ai/"}
)

# Default number of application-level retries for JSON parse/validation failures.
_DEFAULT_JSON_PARSE_RETRIES = 2

# Finish reasons that indicate the response was cut off prematurely.
_TRUNCATION_FINISH_REASONS = frozenset({"length", "max_tokens", "content_filter"})


def _supports_native_structured_output(model: str) -> bool:
    """Heuristic: does the model string imply native response_format support?"""
    lowered = model.lower()
    # Models without a prefix default to OpenAI routing in litellm.
    if "/" not in lowered:
        return True
    return any(lowered.startswith(prefix) for prefix in _NATIVE_STRUCTURED_PREFIXES)


def _extract_json_payload(text: str) -> object:
    """Extract a JSON object/array from LLM text (fenced block or raw)."""
    match = _FENCED_JSON_RE.search(text)
    raw = match.group(1) if match else text.strip()
    if not match:
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end != -1 and end > start:
            raw = raw[start : end + 1]
    return json.loads(raw)


def _repair_truncated_json(text: str) -> str:
    """Attempt best-effort repair of truncated JSON from LLM output.

    Common truncation patterns:
      - Unterminated strings (missing closing quote)
      - Unclosed arrays/objects (missing ] or })
      - Trailing commas before closing brackets

    This is a heuristic repair — it will not fix all possible malformed JSON,
    but handles the most frequent LLM truncation failure modes.
    """
    # Strip any trailing whitespace and incomplete markdown fencing.
    repaired = text.rstrip()
    if repaired.endswith("```"):
        repaired = repaired[:-3].rstrip()

    # Track bracket state to determine what closures are needed.
    in_string = False
    escape_next = False
    open_stack: list[str] = []  # stack of '{' and '['

    for ch in repaired:
        if escape_next:
            escape_next = False
            continue
        if ch == "\\":
            if in_string:
                escape_next = True
            continue
        if ch == '"' and not escape_next:
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch in ("{", "["):
            open_stack.append(ch)
        elif ch == "}" and open_stack and open_stack[-1] == "{":
            open_stack.pop()
        elif ch == "]" and open_stack and open_stack[-1] == "[":
            open_stack.pop()

    # If we're still inside a string, close it.
    if in_string:
        repaired += '"'

    # Remove any trailing comma before we close brackets.
    repaired = repaired.rstrip()
    if repaired.endswith(","):
        repaired = repaired[:-1]

    # Close any unclosed brackets/braces in reverse order.
    for opener in reversed(open_stack):
        # Remove trailing commas that may precede our injected closure.
        repaired = repaired.rstrip()
        if repaired.endswith(","):
            repaired = repaired[:-1]
        repaired += "]" if opener == "[" else "}"

    return repaired


def _get_finish_reason(response: object) -> str | None:
    """Extract the finish_reason from a litellm response."""
    choices = getattr(response, "choices", None)
    if choices and len(choices) > 0:
        reason: str | None = getattr(choices[0], "finish_reason", None)
        return reason
    return None


def _is_truncated_response(response: object) -> bool:
    """Detect whether the LLM response was truncated due to token limits."""
    finish_reason = _get_finish_reason(response)
    if finish_reason and finish_reason.lower() in _TRUNCATION_FINISH_REASONS:
        return True
    return False


def _schema_instruction(output_type: type[StructuredOutputT]) -> str:
    """Prompt suffix that instructs the model to return JSON matching the schema."""
    schema = json.dumps(output_type.model_json_schema(), separators=(",", ":"))
    return (
        "Respond with a single JSON object that validates against this schema. "
        "Do not include markdown outside one optional ```json fenced block. "
        "Do not invent fields that are not in the schema.\n\n"
        f"JSON schema for {output_type.__name__}:\n{schema}"
    )


class LLMResponseTruncatedError(ValueError):
    """Raised when the LLM response was truncated (finish_reason=length)."""


class LLMJSONParseError(ValueError):
    """Raised when the LLM response could not be parsed as valid JSON."""


class UniversalLLMProvider:
    """LLMProvider backed by litellm — routes to any supported backend.

    Configuration is injected at construction time from settings. The provider
    does not read environment variables itself; all config flows through the
    Settings → composition root → here pattern.

    Structured output strategy:
      1. If the backend supports native JSON schema (OpenAI, Azure, Gemini, etc.),
         use ``response_format={"type": "json_schema", ...}`` for guaranteed compliance.
      2. Otherwise, embed the schema in the prompt and parse the response text.

    Resilience strategy:
      - Detects truncated responses via finish_reason before attempting parse.
      - Attempts heuristic JSON repair for truncated output.
      - Retries the full LLM call on JSON parse/validation failures (configurable).
    """

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None = None,
        api_key_provider: Any | None = None,
        base_url: str | None = None,
        api_version: str | None = None,
        temperature: float = 0.0,
        max_retries: int = 2,
        timeout: int = 600,
        json_parse_retries: int = _DEFAULT_JSON_PARSE_RETRIES,
        extra_litellm_params: dict[str, Any] | None = None,
    ) -> None:
        if not model.strip():
            raise ValueError(
                "LLM_MODEL is required (e.g. 'openai/gpt-4o', "
                "'anthropic/claude-sonnet-4-20250514')"
            )
        self._model = model.strip()
        self._api_key = api_key
        self._api_key_provider = api_key_provider
        self._base_url = base_url
        self._api_version = api_version
        self._temperature = temperature
        self._max_retries = max_retries
        self._timeout = timeout
        self._json_parse_retries = json_parse_retries
        self._extra = extra_litellm_params or {}
        self._use_native_structured = _supports_native_structured_output(self._model)

    def _resolve_api_key(self) -> str | None:
        """Resolve the API key, preferring the dynamic provider over static key.

        The provider pattern supports backends like Vertex AI where the bearer
        token expires and must be refreshed on each request.
        """
        if self._api_key_provider is not None:
            key: str | None = self._api_key_provider()
            return key
        return self._api_key

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_type: type[StructuredOutputT],
        metadata: Mapping[str, str] | None = None,
    ) -> StructuredOutputT:
        """Call the LLM and return a validated Pydantic model instance.

        Automatically retries on JSON parse failures up to ``json_parse_retries``
        times with exponential backoff.
        """
        import litellm

        started_at = start_timer()
        event_metadata = dict(metadata or {})

        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt.strip()},
            {"role": "user", "content": user_prompt.strip()},
        ]

        # Build kwargs for litellm.acompletion
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_completion_tokens": 16384,
            "num_retries": self._max_retries,
            "timeout": self._timeout,
            **self._extra,
        }
        resolved_key = self._resolve_api_key()
        if resolved_key:
            kwargs["api_key"] = resolved_key
        if self._base_url:
            kwargs["api_base"] = self._base_url
        if self._api_version:
            kwargs["api_version"] = self._api_version

        if self._use_native_structured:
            # Native structured output: provider guarantees JSON conformance.
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": output_type.__name__,
                    "strict": True,
                    "schema": output_type.model_json_schema(),
                },
            }
        else:
            # Fallback: embed schema instructions in the user message.
            messages[-1]["content"] = (
                f"{user_prompt.strip()}\n\n{_schema_instruction(output_type)}"
            )

        last_error: Exception | None = None

        for attempt in range(1, self._json_parse_retries + 2):  # +2: 1 initial + N retries
            try:
                response = await litellm.acompletion(**kwargs)
                text = response.choices[0].message.content or ""
                token_usage = _extract_usage(response)
                truncated = _is_truncated_response(response)
                finish_reason = _get_finish_reason(response)

                if truncated:
                    _log.warning(
                        "llm.response_truncated",
                        model=self._model,
                        finish_reason=finish_reason,
                        response_length=len(text),
                        attempt=attempt,
                        workflow_id=event_metadata.get("workflow_id"),
                        agent=event_metadata.get("agent"),
                    )

                result = self._parse_output(text, output_type, truncated=truncated)

                emit_event(
                    "llm.completed",
                    started_at=started_at,
                    status="success",
                    workflow_id=event_metadata.get("workflow_id"),
                    ticket_id=event_metadata.get("ticket_id") or None,
                    agent=event_metadata.get("agent"),
                    model=self._model,
                    token_usage=token_usage,
                )
                return result

            except (LLMJSONParseError, LLMResponseTruncatedError, ValidationError) as exc:
                last_error = exc
                _log.warning(
                    "llm.json_parse_retry",
                    model=self._model,
                    attempt=attempt,
                    max_attempts=self._json_parse_retries + 1,
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:500],
                    workflow_id=event_metadata.get("workflow_id"),
                    agent=event_metadata.get("agent"),
                )
                if attempt <= self._json_parse_retries:
                    # Exponential backoff: 1s, 2s, 4s...
                    await asyncio.sleep(min(2 ** (attempt - 1), 8))
                    continue
                # Exhausted retries — fall through to raise.
                break

            except Exception as exc:
                # Non-retryable errors (network, auth, etc.) — fail immediately.
                emit_event(
                    "llm.completed",
                    started_at=started_at,
                    status="error",
                    workflow_id=event_metadata.get("workflow_id"),
                    ticket_id=event_metadata.get("ticket_id") or None,
                    agent=event_metadata.get("agent"),
                    model=self._model,
                    token_usage=None,
                    error=sanitize_error(exc),
                )
                raise

        # All retries exhausted — emit error event and raise the last parse error.
        emit_event(
            "llm.completed",
            started_at=started_at,
            status="error",
            workflow_id=event_metadata.get("workflow_id"),
            ticket_id=event_metadata.get("ticket_id") or None,
            agent=event_metadata.get("agent"),
            model=self._model,
            token_usage=None,
            error=(
                sanitize_error(last_error)
                if last_error
                else {"type": "Unknown", "message": "JSON parse retries exhausted"}
            ),
        )
        raise ValueError(
            f"LLM ({self._model}) failed to return valid JSON after "
            f"{self._json_parse_retries + 1} attempts: {last_error}"
        ) from last_error

    def _parse_output(
        self,
        text: str,
        output_type: type[StructuredOutputT],
        *,
        truncated: bool = False,
    ) -> StructuredOutputT:
        """Parse the LLM text response into a validated Pydantic model.

        If the response was truncated, attempts heuristic JSON repair before
        raising. Raises LLMJSONParseError (retryable) on parse failures.
        """
        try:
            data = _extract_json_payload(text)
        except json.JSONDecodeError as initial_exc:
            # If response was truncated, attempt repair before giving up.
            if truncated:
                _log.info(
                    "llm.attempting_json_repair",
                    model=self._model,
                    response_length=len(text),
                )
                repaired = _repair_truncated_json(text)
                try:
                    data = _extract_json_payload(repaired)
                except json.JSONDecodeError:
                    raise LLMResponseTruncatedError(
                        f"LLM ({self._model}) response was truncated "
                        f"(finish_reason=length) and JSON repair failed: {initial_exc}"
                    ) from initial_exc
            else:
                # Not truncated but still invalid — try repair as best-effort.
                repaired = _repair_truncated_json(text)
                try:
                    data = _extract_json_payload(repaired)
                except json.JSONDecodeError:
                    raise LLMJSONParseError(
                        f"LLM ({self._model}) did not return valid JSON: {initial_exc}"
                    ) from initial_exc

        try:
            return output_type.model_validate(data)
        except ValidationError as exc:
            raise LLMJSONParseError(
                f"LLM ({self._model}) JSON did not match {output_type.__name__}: {exc}"
            ) from exc


def _extract_usage(response: object) -> Mapping[str, int] | None:
    """Pull token usage from a litellm response if available."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return None
    result: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        val = getattr(usage, key, None)
        if isinstance(val, int):
            result[key] = val
    return result or None
