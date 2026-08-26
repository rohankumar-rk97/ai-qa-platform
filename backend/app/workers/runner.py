from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from backend.app.core.logging import get_logger
from backend.app.core.observability import emit_event, sanitize_error, start_timer
from backend.app.workers.jobs import DurableJobStore, WorkflowJob

JobHandler = Callable[[WorkflowJob], Awaitable[None]]


class DurableWorkflowWorker:
    def __init__(
        self,
        store: DurableJobStore,
        handler: JobHandler,
        *,
        worker_id: str,
        lease_seconds: int = 60,
        retry_base_seconds: int = 5,
    ) -> None:
        if lease_seconds < 1 or retry_base_seconds < 1:
            raise ValueError("Worker timing values must be positive")
        self._store = store
        self._handler = handler
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._retry_base_seconds = retry_base_seconds
        self._logger = get_logger(component="workflow_worker", worker_id=worker_id)

    async def run_one(self) -> bool:
        job = await self._store.lease_next(self._worker_id, self._lease_seconds)
        if job is None:
            return False
        started_at = start_timer()
        try:
            await self._handler(job)
        except Exception as exc:
            sanitized = sanitize_error(exc)
            error = sanitized["type"]
            self._logger.error(
                "workflow_job_failed",
                job_id=str(job.id),
                workflow_id=job.workflow_id,
                attempt=job.attempts,
            )
            if job.attempts >= job.max_attempts:
                await self._store.fail(job.id, self._worker_id, error=error)
            else:
                delay = self._retry_base_seconds * (2 ** max(job.attempts - 1, 0))
                await self._store.retry(
                    job.id,
                    self._worker_id,
                    error=error,
                    available_at=datetime.now(UTC) + timedelta(seconds=delay),
                )
            emit_event(
                "workflow.job.completed",
                started_at=started_at,
                status="error",
                workflow_id=job.workflow_id,
                ticket_id=job.state.ticket_id,
                node="durable_job",
                error=sanitized,
            )
            return True
        await self._store.complete(job.id, self._worker_id)
        self._logger.info(
            "workflow_job_completed", job_id=str(job.id), workflow_id=job.workflow_id
        )
        emit_event(
            "workflow.job.completed",
            started_at=started_at,
            status="success",
            workflow_id=job.workflow_id,
            ticket_id=job.state.ticket_id,
            node="durable_job",
        )
        return True
