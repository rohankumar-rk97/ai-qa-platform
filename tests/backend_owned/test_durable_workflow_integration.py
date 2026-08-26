from contextlib import AbstractAsyncContextManager
from typing import Any, cast
from uuid import uuid4

import pytest
from backend.app.composition import build_workflow_components
from backend.app.core.config import Settings
from backend.app.core.exceptions import ConfigurationError
from backend.app.database.models import ApprovalRecord, JobRecord, WorkflowRecord
from backend.app.database.repositories import WorkflowRepository
from backend.app.workers.workflow_worker import InvokableGraph, WorkflowJobDispatcher
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class FakeSession:
    def __init__(self, workflow: WorkflowRecord) -> None:
        self.workflow = workflow
        self.added: list[object] = []
        self.scalar_results: list[object | None] = []

    async def get(self, model: object, identifier: object, **kwargs: object) -> object | None:
        del kwargs
        if model is WorkflowRecord and identifier == self.workflow.id:
            return self.workflow
        return next(
            (
                item
                for item in self.added
                if isinstance(item, ApprovalRecord) and item.id == identifier
            ),
            None,
        )

    async def scalar(self, statement: object) -> object | None:
        del statement
        return self.scalar_results.pop(0) if self.scalar_results else None

    def add(self, value: object) -> None:
        self.added.append(value)

    def add_all(self, values: Any) -> None:
        self.added.extend(values)

    async def flush(self) -> None:
        for item in self.added:
            if isinstance(item, (ApprovalRecord, JobRecord)) and item.id is None:
                item.id = uuid4()

    async def commit(self) -> None:
        return None

    async def refresh(self, value: object) -> None:
        del value


class FakeSessionContext(AbstractAsyncContextManager[FakeSession]):
    def __init__(self, session: FakeSession) -> None:
        self.session = session

    async def __aexit__(self, *args: object) -> None:
        del args

    async def __aenter__(self) -> FakeSession:
        return self.session


class FakeSessions:
    def __init__(self, session: FakeSession) -> None:
        self.session = session

    def __call__(self) -> FakeSessionContext:
        return FakeSessionContext(self.session)

    def begin(self) -> FakeSessionContext:
        return FakeSessionContext(self.session)


class FakeInterrupt:
    def __init__(self, gate: str) -> None:
        self.value = {"gate": gate}


class FakeGraph:
    def __init__(self) -> None:
        self.value: object = None
        self.config: object = None

    async def ainvoke(self, value: object, config: object) -> dict[str, Any]:
        self.value = value
        self.config = config
        return {
            "status": "waiting_approval",
            "__interrupt__": [FakeInterrupt("test_cases")],
        }


def make_workflow(*, status: str = "queued", pending_gate: str | None = None) -> WorkflowRecord:
    return WorkflowRecord(
        id=uuid4(),
        ticket_id="42",
        repository="repo",
        automation_profile="python-pytest-playwright",
        created_by="tester",
        status=status,
        state={"pending_gate": pending_gate} if pending_gate else {},
        version=1,
    )


async def test_test_approval_atomically_queues_resume_without_pr_authorization() -> None:
    workflow = make_workflow(status="waiting_approval", pending_gate="test_cases")
    session = FakeSession(workflow)
    session.scalar_results = [workflow, None]

    approval = await WorkflowRepository(cast(AsyncSession, session)).approve(
        workflow.id, "test_cases", "approve", "looks good", "approver"
    )

    assert isinstance(approval, ApprovalRecord)
    jobs = [item for item in session.added if isinstance(item, JobRecord)]
    assert len(jobs) == 1
    assert jobs[0].job_type == "resume_workflow"
    assert jobs[0].payload["decision"] == "approve"
    assert workflow.status == "running"
    assert "final_approval_status" not in workflow.state
    assert workflow.state["pending_gate"] == "test_cases"


async def test_wrong_gate_approval_is_rejected_without_side_effects() -> None:
    workflow = make_workflow(status="waiting_approval", pending_gate="test_cases")
    session = FakeSession(workflow)
    session.scalar_results = [workflow]

    with pytest.raises(ValueError, match="does not match"):
        await WorkflowRepository(cast(AsyncSession, session)).approve(
            workflow.id, "pull_request", "approve", None, "approver"
        )

    assert session.added == []
    assert workflow.status == "waiting_approval"


async def test_stale_approval_is_rejected_after_transition_started() -> None:
    workflow = make_workflow(status="running", pending_gate="test_cases")
    session = FakeSession(workflow)
    session.scalar_results = [workflow]

    with pytest.raises(ValueError, match="not waiting"):
        await WorkflowRepository(cast(AsyncSession, session)).approve(
            workflow.id, "test_cases", "approve", None, "approver"
        )

    assert session.added == []


async def test_worker_dispatches_initial_workflow_with_stable_thread_id() -> None:
    workflow = make_workflow()
    session = FakeSession(workflow)
    graph = FakeGraph()
    dispatcher = WorkflowJobDispatcher(
        cast(InvokableGraph, graph),
        cast(async_sessionmaker[AsyncSession], FakeSessions(session)),
    )
    dispatcher._persist_result = cast(  # noqa: SLF001
        Any, lambda *args, **kwargs: _noop()
    )

    await dispatcher.dispatch(uuid4(), "run_workflow", {"workflow_id": str(workflow.id)})

    assert graph.config == {"configurable": {"thread_id": str(workflow.id)}}


async def test_worker_persists_interrupt_gate_and_clears_consumed_transition() -> None:
    workflow = make_workflow(status="running", pending_gate="test_cases")
    workflow.state["pending_approval_id"] = "approval-1"
    session = FakeSession(workflow)
    dispatcher = WorkflowJobDispatcher(
        cast(InvokableGraph, FakeGraph()),
        cast(async_sessionmaker[AsyncSession], FakeSessions(session)),
    )

    await dispatcher._persist_result(  # noqa: SLF001
        workflow.id,
        uuid4(),
        {"__interrupt__": [FakeInterrupt("pull_request")], "status": "running"},
        consumed_gate="test_cases",
        approval_id="approval-1",
    )

    assert workflow.status == "waiting_approval"
    assert workflow.state["pending_gate"] == "pull_request"
    assert workflow.state["pending_approval_id"] is None
    assert workflow.state["consumed_approvals"] == {"test_cases": "approval-1"}


async def test_worker_result_persistence_is_idempotent_per_job() -> None:
    workflow = make_workflow(status="running")
    session = FakeSession(workflow)
    session.scalar_results = [uuid4()]
    dispatcher = WorkflowJobDispatcher(
        cast(InvokableGraph, FakeGraph()),
        cast(async_sessionmaker[AsyncSession], FakeSessions(session)),
    )

    await dispatcher._persist_result(  # noqa: SLF001
        workflow.id,
        uuid4(),
        {"status": "completed", "requirement": {"title": "must not duplicate"}},
    )

    assert workflow.version == 1
    assert session.added == []


async def test_create_pull_request_job_cannot_resume_or_implicitly_approve() -> None:
    workflow = make_workflow(status="waiting_approval", pending_gate="pull_request")
    session = FakeSession(workflow)
    graph = FakeGraph()
    dispatcher = WorkflowJobDispatcher(
        cast(InvokableGraph, graph),
        cast(async_sessionmaker[AsyncSession], FakeSessions(session)),
    )

    with pytest.raises(ValueError, match="Unsupported workflow job type"):
        await dispatcher.dispatch(uuid4(), "create_pull_request", {"workflow_id": str(workflow.id)})

    assert graph.value is None


async def _noop() -> None:
    return None


def test_missing_live_configuration_fails_when_components_are_built() -> None:
    settings = Settings(
        _env_file=None,
        app_env="test",
        cursor_api_key=None,
        llm_model=None,
        azure_repos_allowed_repositories=[],
    )
    with pytest.raises(ConfigurationError, match="LLM_MODEL"):
        build_workflow_components(settings, cast(async_sessionmaker[AsyncSession], object()))
