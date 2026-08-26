from datetime import datetime
from uuid import UUID

from backend.app.models.workflow import QAWorkflowState
from backend.app.workers.jobs import WorkflowJob
from backend.app.workers.runner import DurableWorkflowWorker


class FakeStore:
    def __init__(self, job: WorkflowJob) -> None:
        self.job = job
        self.completed = False
        self.retried = False
        self.failed = False
        self.error: str | None = None

    async def enqueue(self, job: WorkflowJob) -> UUID:
        return job.id

    async def lease_next(self, worker_id: str, lease_seconds: int) -> WorkflowJob | None:
        return self.job

    async def complete(self, job_id: UUID, worker_id: str) -> None:
        self.completed = True

    async def retry(
        self, job_id: UUID, worker_id: str, *, error: str, available_at: datetime
    ) -> None:
        self.retried = True
        self.error = error

    async def fail(self, job_id: UUID, worker_id: str, *, error: str) -> None:
        self.failed = True
        self.error = error

    async def heartbeat(self, job_id: UUID, worker_id: str, lease_seconds: int) -> None:
        pass


def make_job(*, attempts: int = 1, max_attempts: int = 3) -> WorkflowJob:
    state = QAWorkflowState(
        workflow_id="wf-1",
        ticket_id="T-1",
        repository="repo",
        automation_profile="pytest",
    )
    return WorkflowJob(
        workflow_id="wf-1",
        state=state,
        attempts=attempts,
        max_attempts=max_attempts,
        idempotency_key="ticket:T-1",
    )


async def test_worker_completes_successful_job() -> None:
    store = FakeStore(make_job())

    async def handler(_: WorkflowJob) -> None:
        return None

    assert await DurableWorkflowWorker(store, handler, worker_id="w1").run_one()
    assert store.completed


async def test_worker_retries_transient_failure() -> None:
    store = FakeStore(make_job())
    sensitive_value = "secret-token-value"

    async def handler(_: WorkflowJob) -> None:
        raise RuntimeError(sensitive_value)

    await DurableWorkflowWorker(store, handler, worker_id="w1").run_one()

    assert store.retried
    assert not store.failed
    assert store.error == "RuntimeError"
    assert sensitive_value not in str(store.error)
