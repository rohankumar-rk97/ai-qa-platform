import pytest
from backend.app.core.observability import ObservabilityEvent, set_observability_sink
from backend.app.models.workflow import QAWorkflowState
from backend.app.workflows.qa import _observed_node
from langgraph.errors import GraphInterrupt


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[ObservabilityEvent] = []

    def emit(self, event: ObservabilityEvent) -> None:
        self.events.append(event)


@pytest.fixture
def sink() -> RecordingSink:
    recorder = RecordingSink()
    previous = set_observability_sink(recorder)
    yield recorder
    set_observability_sink(previous)


def _state() -> QAWorkflowState:
    return QAWorkflowState(
        workflow_id="wf-1",
        ticket_id="163207",
        repository="TTL-QA/tbo-api-automation",
        automation_profile="python-pytest-playwright",
    )


async def test_human_gate_interrupt_is_not_reported_as_error(sink: RecordingSink) -> None:
    def gate(_: QAWorkflowState) -> dict[str, object]:
        raise GraphInterrupt(())

    node = _observed_node("test_approval", gate)

    with pytest.raises(GraphInterrupt):
        await node.ainvoke(_state())

    (event,) = sink.events
    assert event.node == "test_approval"
    assert event.status == "interrupted"
    assert event.error is None


async def test_real_failure_is_still_reported_as_error(sink: RecordingSink) -> None:
    def boom(_: QAWorkflowState) -> dict[str, object]:
        raise RuntimeError("cannot represent an object")

    node = _observed_node("generate_test_cases", boom)

    with pytest.raises(RuntimeError):
        await node.ainvoke(_state())

    (event,) = sink.events
    assert event.status == "error"
    assert event.error is not None
