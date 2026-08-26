"""Persist workflow-scoped observability events so the UI can show a per-session log.

Structured logs are the source of truth while a job runs, but they are process-wide and
interleave every workflow the worker touches. Mirroring the workflow-scoped subset into
`workflow_events` gives operators a timeline for one session without shell access.

Recording is best-effort: it must never slow down or fail a workflow. Events are buffered
in a bounded deque (thread-safe, drops oldest under pressure) and drained by a background
task, so `emit` stays non-blocking and safe to call from any thread.
"""

import asyncio
from collections import deque
from collections.abc import Iterable
from contextlib import suppress
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.logging import get_logger
from backend.app.core.observability import ObservabilityEvent, ObservabilitySink
from backend.app.database.models import WorkflowEventRecord

# Only events that describe a single workflow's progress are worth persisting; anything
# without a workflow_id belongs to the worker process, not a session.
RECORDED_EVENTS = frozenset(
    {
        "workflow.node.completed",
        "workflow.job.completed",
        "agent.completed",
        "llm.completed",
        "attachment_context.extracted",
    }
)

logger = get_logger(component="event_recorder")


class WorkflowEventRecorder:
    """An ObservabilitySink that mirrors workflow-scoped events into the database."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        delegate: ObservabilitySink | None = None,
        capacity: int = 2000,
        flush_interval_seconds: float = 1.0,
        recorded_events: Iterable[str] = RECORDED_EVENTS,
    ) -> None:
        self._sessions = sessions
        self._delegate = delegate
        self._buffer: deque[ObservabilityEvent] = deque(maxlen=capacity)
        self._flush_interval = flush_interval_seconds
        self._recorded_events = frozenset(recorded_events)
        self._task: asyncio.Task[None] | None = None

    def emit(self, event: ObservabilityEvent) -> None:
        if self._delegate is not None:
            self._delegate.emit(event)
        if event.workflow_id is None or event.event not in self._recorded_events:
            return
        # deque.append is atomic and drops the oldest entry at capacity, so a slow or
        # failing database can never block the workflow that produced the event.
        self._buffer.append(event)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        self._task = None
        await self.flush()

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._flush_interval)
            await self.flush()

    async def flush(self) -> None:
        pending = self._drain()
        if not pending:
            return
        try:
            async with self._sessions.begin() as session:
                for event in pending:
                    record = _to_record(event)
                    if record is not None:
                        session.add(record)
        except Exception:
            # Losing a log line must never surface as a workflow failure.
            logger.warning("workflow_event_persist_failed", dropped=len(pending))

    def _drain(self) -> list[ObservabilityEvent]:
        drained: list[ObservabilityEvent] = []
        while self._buffer:
            drained.append(self._buffer.popleft())
        return drained


def _to_record(event: ObservabilityEvent) -> WorkflowEventRecord | None:
    if event.workflow_id is None:
        return None
    try:
        workflow_id = UUID(event.workflow_id)
    except ValueError:
        return None
    payload: dict[str, object] = {
        "node": event.node,
        "status": event.status,
        "duration_ms": round(event.duration * 1000, 1),
    }
    if event.agent is not None:
        payload["agent"] = event.agent
    if event.model is not None:
        payload["model"] = event.model
    if event.token_usage is not None:
        payload["token_usage"] = dict(event.token_usage)
    if event.error is not None:
        payload["error"] = dict(event.error)
    if event.extra is not None:
        payload.update(event.extra)
    return WorkflowEventRecord(
        workflow_id=workflow_id,
        event_type=event.event,
        payload=payload,
        created_at=_parse_timestamp(event.timestamp),
    )


def _parse_timestamp(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return datetime.now(UTC)
