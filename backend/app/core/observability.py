from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar, Token
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Protocol

from backend.app.core.logging import get_logger

TokenUsage = Mapping[str, int] | None


@dataclass(frozen=True, slots=True)
class ObservabilityEvent:
    event: str
    workflow_id: str | None
    ticket_id: str | None
    node: str | None
    agent: str | None
    timestamp: str
    duration: float
    status: str
    model: str | None
    token_usage: TokenUsage
    error: Mapping[str, str] | None
    extra: Mapping[str, object] | None = None


class ObservabilitySink(Protocol):
    """Exporter-neutral hook suitable for a future OpenTelemetry adapter."""

    def emit(self, event: ObservabilityEvent) -> None: ...


class NoOpObservabilitySink:
    def emit(self, event: ObservabilityEvent) -> None:
        del event


class StructuredLogObservabilitySink:
    def emit(self, event: ObservabilityEvent) -> None:
        attributes = asdict(event)
        attributes.pop("event")
        get_logger(component="observability").info(event.event, **attributes)


@dataclass(frozen=True, slots=True)
class WorkflowContext:
    workflow_id: str | None = None
    ticket_id: str | None = None
    node: str | None = None


_sink: ObservabilitySink = NoOpObservabilitySink()
_workflow_context: ContextVar[WorkflowContext | None] = ContextVar(
    "observability_workflow_context", default=None
)


def configure_observability(mode: str) -> None:
    global _sink
    if mode == "noop":
        _sink = NoOpObservabilitySink()
    elif mode == "structured_log":
        _sink = StructuredLogObservabilitySink()
    else:
        raise ValueError("Unsupported observability mode")


def set_observability_sink(sink: ObservabilitySink) -> ObservabilitySink:
    """Install a process-local sink and return the previous sink for safe restoration."""
    global _sink
    previous = _sink
    _sink = sink
    return previous


def get_observability_sink() -> ObservabilitySink:
    """Return the active sink so a decorator can wrap rather than replace it."""
    return _sink


def get_workflow_context() -> WorkflowContext:
    return _workflow_context.get() or WorkflowContext()


def bind_workflow_context(
    *, workflow_id: str | None, ticket_id: str | None, node: str | None
) -> Token[WorkflowContext | None]:
    return _workflow_context.set(
        WorkflowContext(workflow_id=workflow_id, ticket_id=ticket_id, node=node)
    )


def reset_workflow_context(token: Token[WorkflowContext | None]) -> None:
    _workflow_context.reset(token)


_SECRET_PATTERNS = (
    "sk-",
    "bearer ",
    "token=",
    "api_key=",
    "password=",
    "secret=",
)


def sanitize_error(exc: BaseException) -> dict[str, str]:
    """Return an error descriptor with the exception message for debuggability.

    If the message appears to contain a secret (API key, token, etc.) the message
    is replaced with a generic placeholder. Otherwise the real message is included
    so operators can diagnose failures from the event log.
    """
    message = str(exc).strip()
    if not message:
        message = "operation failed"
    # Redact if the message looks like it contains a secret value.
    lowered = message.lower()
    if any(pattern in lowered for pattern in _SECRET_PATTERNS):
        message = "operation failed"
    # Truncate to a reasonable length for DB storage and log readability.
    if len(message) > 1000:
        message = message[:997] + "..."
    return {"type": type(exc).__name__, "message": message}


def start_timer() -> float:
    return monotonic()


def emit_event(
    event: str,
    *,
    started_at: float,
    status: str,
    workflow_id: str | None = None,
    ticket_id: str | None = None,
    node: str | None = None,
    agent: str | None = None,
    model: str | None = None,
    token_usage: TokenUsage = None,
    error: Mapping[str, str] | None = None,
    extra: Mapping[str, object] | None = None,
) -> None:
    context = get_workflow_context()
    _sink.emit(
        ObservabilityEvent(
            event=event,
            workflow_id=workflow_id or context.workflow_id,
            ticket_id=ticket_id or context.ticket_id,
            node=node or context.node,
            agent=agent,
            timestamp=datetime.now(UTC).isoformat(),
            duration=max(0.0, monotonic() - started_at),
            status=status,
            model=model,
            token_usage=token_usage,
            error=error,
            extra=extra,
        )
    )
