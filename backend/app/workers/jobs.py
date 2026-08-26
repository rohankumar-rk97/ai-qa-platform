from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import Field

from backend.app.models.common import StrictModel
from backend.app.models.workflow import QAWorkflowState


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkflowJob(StrictModel):
    id: UUID = Field(default_factory=uuid4)
    workflow_id: str
    state: QAWorkflowState
    status: JobStatus = JobStatus.QUEUED
    attempts: int = Field(default=0, ge=0)
    max_attempts: int = Field(default=3, ge=1)
    idempotency_key: str = Field(min_length=1)
    available_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    last_error: str | None = None


class DurableJobStore(Protocol):
    async def enqueue(self, job: WorkflowJob) -> UUID: ...

    async def lease_next(self, worker_id: str, lease_seconds: int) -> WorkflowJob | None: ...

    async def complete(self, job_id: UUID, worker_id: str) -> None: ...

    async def retry(
        self, job_id: UUID, worker_id: str, *, error: str, available_at: datetime
    ) -> None: ...

    async def fail(self, job_id: UUID, worker_id: str, *, error: str) -> None: ...

    async def heartbeat(self, job_id: UUID, worker_id: str, lease_seconds: int) -> None: ...
