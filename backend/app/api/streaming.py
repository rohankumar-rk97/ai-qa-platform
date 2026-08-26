"""SSE streaming endpoint for real-time workflow run events.

The LangGraph workflow runs inside the worker process. This endpoint bridges
the gap by tailing the workflow_events table and state changes, streaming
them as Server-Sent Events to the frontend.

Event types emitted:
  - node_start: A workflow node has begun executing.
  - node_complete: A workflow node finished (includes output summary).
  - thought_chunk: Streaming LLM reasoning text (when available from event payload).
  - tool_call: A tool was invoked by an agent.
  - attachment_context: Attachment/Figma extraction completed (includes details).
  - status_change: The workflow's overall status changed.
  - heartbeat: Keep-alive ping (every 15s of inactivity).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.constants import WorkflowStatus
from backend.app.core.security import Principal, current_principal
from backend.app.database.models import WorkflowEventRecord, WorkflowRecord
from backend.app.database.session import get_session

router = APIRouter(prefix="/api/v1/runs")
Session = Annotated[AsyncSession, Depends(get_session)]
Authenticated = Annotated[Principal, Depends(current_principal)]

# Terminal workflow statuses — stop streaming once we reach one of these.
_TERMINAL_STATUSES = frozenset(
    {
        WorkflowStatus.COMPLETED.value,
        WorkflowStatus.FAILED.value,
        WorkflowStatus.REJECTED.value,
        WorkflowStatus.BLOCKED.value,
        WorkflowStatus.CANCELLED.value,
    }
)

_POLL_INTERVAL_SECONDS = 1.0
_HEARTBEAT_INTERVAL_SECONDS = 15.0


def _sse_message(event_type: str, data: dict[str, Any]) -> str:
    """Format a single SSE message."""
    payload = json.dumps(data, default=str)
    return f"event: {event_type}\ndata: {payload}\n\n"


def _map_event(record: WorkflowEventRecord) -> tuple[str, dict[str, Any]] | None:
    """Map a persisted workflow event record to an SSE event tuple (type, data).

    Returns None for events that should not be streamed to the frontend.
    """
    payload = record.payload or {}
    node = payload.get("node")
    event_status = payload.get("status")

    if record.event_type == "workflow.node.completed":
        if event_status == "started":
            return "node_start", {"type": "node_start", "node": node}
        return "node_complete", {
            "type": "node_complete",
            "node": node,
            "duration_ms": payload.get("duration_ms"),
            "output": {
                k: v
                for k, v in payload.items()
                if k not in ("node", "status", "duration_ms", "agent", "model")
            },
        }

    if record.event_type == "agent.completed":
        return "thought_chunk", {
            "type": "thought_chunk",
            "node": node,
            "agent": payload.get("agent"),
            "content": payload.get("model", ""),
        }

    if record.event_type == "llm.completed":
        return "thought_chunk", {
            "type": "thought_chunk",
            "node": node,
            "content": f"LLM call completed ({payload.get('model', 'unknown')})",
        }

    if record.event_type == "attachment_context.extracted":
        return "attachment_context", {
            "type": "attachment_context",
            "node": node,
            "figma_designs": payload.get("figma_designs", []),
            "parsed_documents": payload.get("parsed_documents", []),
            "total_attachments_found": payload.get("total_attachments_found", 0),
            "total_parsed": payload.get("total_parsed", 0),
            "extraction_errors": payload.get("extraction_errors", []),
        }

    if record.event_type in ("workflow.interrupted", "workflow.progressed", "workflow.failed"):
        return "status_change", {
            "type": "status_change",
            "status": event_status or record.event_type.split(".")[-1],
            "node": node,
        }

    # Unrecognized event types are not forwarded.
    return None


async def _event_stream(
    workflow_id: UUID,
    session_factory: Any,
) -> AsyncGenerator[str, None]:
    """Async generator producing SSE text for a workflow run.

    Tails the workflow_events table ordered by created_at, yielding new events
    as they appear. Emits heartbeats during idle periods and terminates when
    the workflow reaches a terminal state.
    """
    last_event_time = datetime(2000, 1, 1, tzinfo=UTC)
    seen_event_ids: set[UUID] = set()
    last_status: str | None = None
    seconds_since_heartbeat = 0.0

    while True:
        async with session_factory() as session:
            # Fetch new events since last poll.
            query = (
                select(WorkflowEventRecord)
                .where(
                    WorkflowEventRecord.workflow_id == workflow_id,
                    WorkflowEventRecord.created_at >= last_event_time,
                )
                .order_by(WorkflowEventRecord.created_at.asc())
                .limit(100)
            )
            result = await session.execute(query)
            events = result.scalars().all()

            for event in events:
                if event.id in seen_event_ids:
                    continue
                seen_event_ids.add(event.id)
                last_event_time = event.created_at
                seconds_since_heartbeat = 0.0

                mapped = _map_event(event)
                if mapped is not None:
                    event_type, data = mapped
                    yield _sse_message(event_type, data)

            # Check current workflow status.
            workflow = await session.get(WorkflowRecord, workflow_id)
            if workflow is not None:
                current_status = workflow.status
                current_node = (workflow.state or {}).get("current_node")

                # Emit status change if it differs from last known.
                if current_status != last_status:
                    last_status = current_status
                    yield _sse_message(
                        "status_change",
                        {
                            "type": "status_change",
                            "status": current_status,
                            "node": current_node,
                        },
                    )

                # Terminate stream on terminal status.
                if current_status in _TERMINAL_STATUSES:
                    yield _sse_message(
                        "stream_end",
                        {"type": "stream_end", "status": current_status},
                    )
                    return

        # Wait before next poll.
        await asyncio.sleep(_POLL_INTERVAL_SECONDS)
        seconds_since_heartbeat += _POLL_INTERVAL_SECONDS

        # Emit heartbeat to keep connection alive.
        if seconds_since_heartbeat >= _HEARTBEAT_INTERVAL_SECONDS:
            yield _sse_message("heartbeat", {"type": "heartbeat"})
            seconds_since_heartbeat = 0.0


@router.get("/{run_id}/stream")
async def stream_workflow_events(
    run_id: UUID,
    _: Authenticated,
    session: Session,
    work_item_id: Annotated[str | None, Query(alias="work_item_id")] = None,
) -> StreamingResponse:
    """Stream real-time SSE events for a workflow run.

    Connects to the workflow's event stream and yields node transitions,
    LLM reasoning chunks, tool calls, and status changes as they happen.

    Falls back gracefully: if the workflow is already in a terminal state,
    returns a single stream_end event and closes.
    """
    # Validate workflow exists.
    workflow = await session.get(WorkflowRecord, run_id)
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow run {run_id} not found",
        )

    # If already terminal, return immediately with final status.
    if workflow.status in _TERMINAL_STATUSES:
        async def _terminal_stream() -> AsyncGenerator[str, None]:
            yield _sse_message(
                "stream_end",
                {"type": "stream_end", "status": workflow.status},
            )

        return StreamingResponse(
            _terminal_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # Get the session factory for the long-lived stream generator.
    from backend.app.database.session import SessionFactory

    return StreamingResponse(
        _event_stream(run_id, SessionFactory),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
