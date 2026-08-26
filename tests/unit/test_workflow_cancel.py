from collections.abc import Mapping
from typing import Any, cast
from uuid import uuid4

import pytest
from backend.app.core.constants import CANCELLABLE_WORKFLOW_STATUSES, WorkflowStatus
from backend.app.core.exceptions import WorkflowCancelledError
from backend.app.database.models import JobRecord, WorkflowEventRecord, WorkflowRecord
from backend.app.database.repositories import WorkflowRepository
from backend.app.workflows.qa import _observed_node
from sqlalchemy.ext.asyncio import AsyncSession


class _ExecuteResult:
    def scalars(self) -> "_ExecuteResult":
        return self

    def all(self) -> list[object]:
        return []


class FakeCancelSession:
    def __init__(self, workflow: WorkflowRecord) -> None:
        self.workflow = workflow
        self.added: list[object] = []
        self.executed = 0

    async def scalar(self, statement: object) -> object | None:
        del statement
        return self.workflow

    async def execute(self, statement: object) -> _ExecuteResult:
        del statement
        self.executed += 1
        return _ExecuteResult()

    def add(self, value: object) -> None:
        self.added.append(value)

    async def commit(self) -> None:
        return None

    async def refresh(self, value: object) -> None:
        del value


def make_workflow(*, status: str = "running") -> WorkflowRecord:
    return WorkflowRecord(
        id=uuid4(),
        ticket_id="42",
        repository="repo",
        automation_profile="python-pytest-playwright",
        created_by="tester",
        status=status,
        state={},
        version=1,
    )


def test_cancellable_statuses_cover_active_paths() -> None:
    assert WorkflowStatus.CANCELLED.value == "cancelled"
    assert {
        WorkflowStatus.QUEUED,
        WorkflowStatus.RUNNING,
        WorkflowStatus.WAITING_APPROVAL,
    } <= CANCELLABLE_WORKFLOW_STATUSES


async def test_cancel_marks_workflow_and_records_event() -> None:
    workflow = make_workflow(status="running")
    session = FakeCancelSession(workflow)

    result = await WorkflowRepository(cast(AsyncSession, session)).cancel(
        workflow.id, "operator", reason="need to tweak catalog"
    )

    assert result.status == "cancelled"
    assert workflow.state["cancel_reason"] == "need to tweak catalog"
    assert workflow.state["cancelled_by"] == "operator"
    assert session.executed == 1
    events = [item for item in session.added if isinstance(item, WorkflowEventRecord)]
    assert len(events) == 1
    assert events[0].event_type == "workflow.cancelled"


async def test_cancel_is_idempotent_when_already_cancelled() -> None:
    workflow = make_workflow(status="cancelled")
    session = FakeCancelSession(workflow)

    result = await WorkflowRepository(cast(AsyncSession, session)).cancel(workflow.id, "operator")

    assert result.status == "cancelled"
    assert session.added == []
    assert session.executed == 0


async def test_cancel_rejects_terminal_workflow() -> None:
    workflow = make_workflow(status="completed")
    session = FakeCancelSession(workflow)

    with pytest.raises(ValueError, match="cannot be cancelled"):
        await WorkflowRepository(cast(AsyncSession, session)).cancel(workflow.id, "operator")


async def test_observed_node_stops_before_work_when_cancelled() -> None:
    called = False

    async def work(state: Any) -> Mapping[str, object]:
        nonlocal called
        called = True
        return {}

    async def cancel_check(workflow_id: str) -> None:
        raise WorkflowCancelledError(f"stopped {workflow_id}")

    node = _observed_node("fetch_ticket", work, cancellation_check=cancel_check)
    state = type("S", (), {"workflow_id": "wf-1", "ticket_id": "42"})()

    with pytest.raises(WorkflowCancelledError, match="stopped wf-1"):
        await node.ainvoke(state)

    assert called is False


def test_job_record_accepts_cancelled_status_literal() -> None:
    job = JobRecord(job_type="run_workflow", payload={}, status="cancelled")
    assert job.status == "cancelled"
