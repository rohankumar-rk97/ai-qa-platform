from dataclasses import asdict

from backend.app.core.observability import (
    ObservabilityEvent,
    emit_event,
    sanitize_error,
    set_observability_sink,
    start_timer,
)
from backend.app.llm.cursor import CursorStructuredProvider, parse_structured_output
from backend.app.main import app
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel


class CapturingSink:
    def __init__(self) -> None:
        self.events: list[ObservabilityEvent] = []

    def emit(self, event: ObservabilityEvent) -> None:
        self.events.append(event)


class Output(BaseModel):
    value: str


def test_event_contract_has_required_fields_and_sanitized_error() -> None:
    sink = CapturingSink()
    previous = set_observability_sink(sink)
    sensitive_value = "sk-do-not-record"
    try:
        emit_event(
            "test.completed",
            started_at=start_timer(),
            status="error",
            workflow_id="wf-1",
            ticket_id="T-1",
            node="node",
            agent="agent",
            model=None,
            token_usage=None,
            error=sanitize_error(RuntimeError(sensitive_value)),
        )
    finally:
        set_observability_sink(previous)

    payload = asdict(sink.events[0])
    assert set(payload) == {
        "event",
        "workflow_id",
        "ticket_id",
        "node",
        "agent",
        "timestamp",
        "duration",
        "status",
        "model",
        "token_usage",
        "error",
        "extra",
    }
    assert sensitive_value not in str(payload)
    assert payload["error"] == {"type": "RuntimeError", "message": "operation failed"}


def test_parse_structured_output_from_fenced_json() -> None:
    text = 'Here you go:\n```json\n{"value": "ok"}\n```\n'
    assert parse_structured_output(text, Output) == Output(value="ok")


async def test_cursor_provider_records_model_on_success(monkeypatch: object) -> None:
    sink = CapturingSink()
    previous = set_observability_sink(sink)
    provider = CursorStructuredProvider(api_key="test-key", model="auto")

    def fake_run(prompt: str) -> str:
        del prompt
        return '{"value": "ok"}'

    monkeypatch.setattr(provider, "_run_prompt", fake_run)  # type: ignore[attr-defined]
    try:
        result = await provider.generate(
            system_prompt="never logged system",
            user_prompt="never logged user",
            output_type=Output,
            metadata={"workflow_id": "wf-1", "ticket_id": "T-1", "agent": "qa"},
        )
    finally:
        set_observability_sink(previous)

    assert result == Output(value="ok")
    event = sink.events[0]
    assert event.model == "auto"
    assert "never logged" not in str(asdict(event))


async def test_correlation_id_is_echoed_or_generated() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        supplied = await client.get("/openapi.json", headers={"X-Request-ID": "request-123"})
        generated = await client.get("/openapi.json", headers={"X-Request-ID": "unsafe value"})

    assert supplied.headers["x-request-id"] == "request-123"
    assert generated.headers["x-request-id"]
    assert " " not in generated.headers["x-request-id"]
