from datetime import UTC, datetime
from types import TracebackType
from uuid import uuid4

import pytest
from backend.app.core.observability import ObservabilityEvent
from backend.app.database.models import WorkflowEventRecord
from backend.app.workers.event_recorder import WorkflowEventRecorder

WORKFLOW_ID = str(uuid4())


def _event(
    *,
    event: str = "workflow.node.completed",
    workflow_id: str | None = WORKFLOW_ID,
    node: str | None = "generate_test_cases",
    status: str = "success",
    duration: float = 1.25,
    agent: str | None = None,
    model: str | None = None,
    error: dict[str, str] | None = None,
) -> ObservabilityEvent:
    return ObservabilityEvent(
        event=event,
        workflow_id=workflow_id,
        ticket_id="163207",
        node=node,
        agent=agent,
        timestamp=datetime.now(UTC).isoformat(),
        duration=duration,
        status=status,
        model=model,
        token_usage=None,
        error=error,
    )


class RecordingDelegate:
    def __init__(self) -> None:
        self.events: list[ObservabilityEvent] = []

    def emit(self, event: ObservabilityEvent) -> None:
        self.events.append(event)


class FakeSession:
    def __init__(self, added: list[object], *, fail: bool = False) -> None:
        self._added = added
        self._fail = fail

    def add(self, value: object) -> None:
        if self._fail:
            raise RuntimeError("database unavailable")
        self._added.append(value)


class FakeSessionFactory:
    """Stands in for async_sessionmaker; only `begin()` is used by the recorder."""

    def __init__(self, *, fail: bool = False) -> None:
        self.added: list[object] = []
        self._fail = fail

    def begin(self) -> "FakeSessionFactory":
        return self

    async def __aenter__(self) -> FakeSession:
        return FakeSession(self.added, fail=self._fail)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        return False


def _recorder(factory: FakeSessionFactory, **kwargs: object) -> WorkflowEventRecorder:
    return WorkflowEventRecorder(factory, **kwargs)  # type: ignore[arg-type]


async def test_persists_workflow_scoped_events() -> None:
    factory = FakeSessionFactory()
    recorder = _recorder(factory)

    recorder.emit(_event(duration=2.5, error=None))
    await recorder.flush()

    (record,) = factory.added
    assert isinstance(record, WorkflowEventRecord)
    assert str(record.workflow_id) == WORKFLOW_ID
    assert record.event_type == "workflow.node.completed"
    assert record.payload["node"] == "generate_test_cases"
    assert record.payload["status"] == "success"
    assert record.payload["duration_ms"] == 2500.0


async def test_records_failure_detail() -> None:
    factory = FakeSessionFactory()
    recorder = _recorder(factory)

    recorder.emit(_event(status="error", error={"type": "RepresenterError", "message": "x"}))
    await recorder.flush()

    (record,) = factory.added
    assert isinstance(record, WorkflowEventRecord)
    assert record.payload["error"] == {"type": "RepresenterError", "message": "x"}


async def test_skips_events_without_a_workflow() -> None:
    factory = FakeSessionFactory()
    recorder = _recorder(factory)

    recorder.emit(_event(workflow_id=None))
    await recorder.flush()

    assert factory.added == []


async def test_skips_unrecorded_event_types() -> None:
    factory = FakeSessionFactory()
    recorder = _recorder(factory)

    recorder.emit(_event(event="workflow.something.else"))
    await recorder.flush()

    assert factory.added == []


async def test_always_forwards_to_the_delegate_sink() -> None:
    delegate = RecordingDelegate()
    recorder = _recorder(FakeSessionFactory(), delegate=delegate)

    recorder.emit(_event(workflow_id=None, event="workflow.something.else"))
    recorder.emit(_event())

    # Structured logging must keep every event, even the ones we do not persist.
    assert len(delegate.events) == 2


async def test_buffer_is_bounded_and_drops_oldest() -> None:
    factory = FakeSessionFactory()
    recorder = _recorder(factory, capacity=2)

    for name in ("first", "second", "third"):
        recorder.emit(_event(node=name))
    await recorder.flush()

    nodes = [record.payload["node"] for record in factory.added]  # type: ignore[attr-defined]
    assert nodes == ["second", "third"]


async def test_database_failure_never_propagates() -> None:
    recorder = _recorder(FakeSessionFactory(fail=True))
    recorder.emit(_event())

    await recorder.flush()  # must not raise


async def test_flush_is_a_no_op_when_idle() -> None:
    factory = FakeSessionFactory(fail=True)
    recorder = _recorder(factory)

    await recorder.flush()

    assert factory.added == []


@pytest.mark.parametrize(
    "event_type",
    ["workflow.node.completed", "workflow.job.completed", "agent.completed", "llm.completed"],
)
async def test_records_each_supported_event_type(event_type: str) -> None:
    factory = FakeSessionFactory()
    recorder = _recorder(factory)

    recorder.emit(_event(event=event_type))
    await recorder.flush()

    assert len(factory.added) == 1
