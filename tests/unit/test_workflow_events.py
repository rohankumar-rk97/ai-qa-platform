from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from backend.app.database.models import WorkflowEventRecord
from backend.app.database.repositories import WorkflowRepository

WORKFLOW_ID = uuid4()


def _record(node: str, created_at: datetime) -> WorkflowEventRecord:
    return WorkflowEventRecord(
        workflow_id=WORKFLOW_ID,
        event_type="workflow.node.completed",
        payload={"node": node},
        created_at=created_at,
    )


class FakeScalars:
    def __init__(self, rows: list[WorkflowEventRecord]) -> None:
        self._rows = rows

    def all(self) -> list[WorkflowEventRecord]:
        return self._rows


class FakeSession:
    """Returns rows in the order the query asks for; the repository owns re-ordering."""

    def __init__(self, rows: list[WorkflowEventRecord]) -> None:
        self.rows = rows

    async def scalars(self, statement: object) -> FakeScalars:
        del statement
        return FakeScalars(self.rows)


def _repository(rows: list[WorkflowEventRecord]) -> WorkflowRepository:
    return WorkflowRepository(FakeSession(rows))  # type: ignore[arg-type]


async def test_limited_events_are_returned_oldest_first() -> None:
    now = datetime.now(UTC)
    # The limited query selects newest-first so the newest slice survives the cut.
    newest_first = [
        _record("review_test_cases", now),
        _record("generate_test_cases", now - timedelta(seconds=30)),
    ]

    events = await _repository(newest_first).events(WORKFLOW_ID, limit=2)

    assert [event.payload["node"] for event in events] == [
        "generate_test_cases",
        "review_test_cases",
    ]


async def test_unlimited_events_keep_query_order() -> None:
    now = datetime.now(UTC)
    oldest_first = [
        _record("generate_test_cases", now - timedelta(seconds=30)),
        _record("review_test_cases", now),
    ]

    events = await _repository(oldest_first).events(WORKFLOW_ID)

    assert [event.payload["node"] for event in events] == [
        "generate_test_cases",
        "review_test_cases",
    ]


@pytest.mark.parametrize("limit", [0, -1])
async def test_rejects_non_positive_limit(limit: int) -> None:
    with pytest.raises(ValueError, match="limit must be positive"):
        await _repository([]).events(WORKFLOW_ID, limit=limit)
