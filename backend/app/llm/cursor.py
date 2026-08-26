"""Cursor SDK structured LLM provider (JSON-in-prompt → Pydantic)."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping
from pathlib import Path

from pydantic import ValidationError

from backend.app.core.observability import emit_event, sanitize_error, start_timer
from backend.app.llm.provider import StructuredOutputT

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", re.DOTALL)


def extract_json_payload(text: str) -> object:
    """Extract a JSON object/array from agent text (fenced block or raw)."""
    match = _FENCED_JSON_RE.search(text)
    raw = match.group(1) if match else text.strip()
    # Prefer the outermost object if the model added prose before/after.
    if not match:
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end != -1 and end > start:
            raw = raw[start : end + 1]
    return json.loads(raw)


def parse_structured_output(text: str, output_type: type[StructuredOutputT]) -> StructuredOutputT:
    try:
        data = extract_json_payload(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Cursor agent did not return valid JSON: {exc}") from exc
    try:
        return output_type.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"Cursor agent JSON did not match {output_type.__name__}: {exc}") from exc


def _schema_instruction(output_type: type[StructuredOutputT]) -> str:
    # Compact schema: indented dumps burn tokens and slow the model without helping accuracy.
    schema = json.dumps(output_type.model_json_schema(), separators=(",", ":"))
    return (
        "Respond with a single JSON object that validates against this schema. "
        "Do not include markdown outside one optional ```json fenced block. "
        "Do not invent fields that are not in the schema.\n\n"
        f"JSON schema for {output_type.__name__}:\n{schema}"
    )


class CursorStructuredProvider:
    """LLMProvider backed by the Cursor SDK (local agent runtime)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "auto",
        cwd: Path | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("CURSOR_API_KEY is required")
        self._api_key = api_key.strip()
        self._model = (model or "auto").strip() or "auto"
        self._cwd = (cwd or Path.cwd()).resolve()

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_type: type[StructuredOutputT],
        metadata: Mapping[str, str] | None = None,
    ) -> StructuredOutputT:
        started_at = start_timer()
        event_metadata = dict(metadata or {})
        prompt = (
            f"{system_prompt.strip()}\n\n"
            f"{_schema_instruction(output_type)}\n\n"
            f"{user_prompt.strip()}"
        )
        try:
            text = await asyncio.to_thread(self._run_prompt, prompt)
            result = parse_structured_output(text, output_type)
        except Exception as exc:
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
        emit_event(
            "llm.completed",
            started_at=started_at,
            status="success",
            workflow_id=event_metadata.get("workflow_id"),
            ticket_id=event_metadata.get("ticket_id") or None,
            agent=event_metadata.get("agent"),
            model=self._model,
            token_usage=None,
        )
        return result

    def _run_prompt(self, prompt: str) -> str:
        from cursor_sdk import Agent, AgentOptions, CursorAgentError, LocalAgentOptions

        # model="auto" lets the Cursor backend pick; local cwd is required for local runtime.
        # Empty setting_sources keeps structured JSON generation free of project skills/rules.
        # tools=[] is critical for latency: the default agent toolset lets the model explore
        # the workspace, which regularly turns a 20–40s JSON reply into multi-minute runs.
        try:
            result = Agent.prompt(
                prompt,
                AgentOptions(
                    api_key=self._api_key,
                    model=self._model,
                    mode="agent",
                    tools=[],
                    local=LocalAgentOptions(
                        cwd=str(self._cwd),
                        setting_sources=[],
                    ),
                ),
            )
        except CursorAgentError as exc:
            raise RuntimeError(f"Cursor agent failed to start: {exc}") from exc
        status = getattr(result, "status", None)
        text = getattr(result, "result", None)
        if status == "error" or text is None:
            raise RuntimeError(f"Cursor agent run failed with status={status!r}")
        return str(text)
