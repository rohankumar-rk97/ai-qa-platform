from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.constants import CANCELLABLE_WORKFLOW_STATUSES, WorkflowStatus
from backend.app.database.models import (
    ApprovalRecord,
    ArtifactRecord,
    ArtifactType,
    JobRecord,
    PromptRecord,
    WorkflowEventRecord,
    WorkflowRecord,
)
from backend.app.models.automation import AutomationPlan, CodeChange, GitChange, PullRequest
from backend.app.models.common import WorkflowError
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.testcase import TestCase, TestScenario
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
    TestCaseValidationResult,
)

_ARTIFACT_ADAPTERS: dict[ArtifactType, TypeAdapter[Any]] = {
    ArtifactType.REQUIREMENT: TypeAdapter(Requirement),
    ArtifactType.SCENARIOS: TypeAdapter(list[TestScenario]),
    ArtifactType.TEST_CASES: TypeAdapter(list[TestCase]),
    ArtifactType.TEST_VALIDATION: TypeAdapter(TestCaseValidationResult),
    ArtifactType.AUTOMATION_PLANS: TypeAdapter(list[AutomationPlan]),
    ArtifactType.CODE_CHANGES: TypeAdapter(list[CodeChange]),
    ArtifactType.CODE_VALIDATION: TypeAdapter(CodeValidationResult),
    ArtifactType.EXECUTION_RESULT: TypeAdapter(ExecutionResult),
    ArtifactType.GIT_RESULT: TypeAdapter(GitChange),
    ArtifactType.PULL_REQUEST: TypeAdapter(PullRequest),
    ArtifactType.REQUIREMENT_VALIDATION: TypeAdapter(RequirementValidationResult),
    ArtifactType.ERRORS: TypeAdapter(list[WorkflowError]),
}


class WorkflowRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        ticket_id: str,
        repository: str,
        automation_profile: str,
        actor_id: str,
        *,
        initial_state: dict[str, object] | None = None,
    ) -> WorkflowRecord:
        record = WorkflowRecord(
            ticket_id=ticket_id,
            repository=repository,
            automation_profile=automation_profile,
            created_by=actor_id,
            state=dict(initial_state or {}),
        )
        self.session.add(record)
        await self.session.flush()
        self.session.add(
            WorkflowEventRecord(
                workflow_id=record.id, event_type="workflow.created", actor_id=actor_id
            )
        )
        self.session.add(
            JobRecord(
                workflow_id=record.id,
                job_type="run_workflow",
                payload={"workflow_id": str(record.id)},
            )
        )
        await self.session.commit()
        await self.session.refresh(record)
        return record

    async def get(self, workflow_id: UUID) -> WorkflowRecord | None:
        return await self.session.get(WorkflowRecord, workflow_id)

    async def list(self, limit: int = 100) -> Sequence[WorkflowRecord]:
        result = await self.session.scalars(
            select(WorkflowRecord).order_by(WorkflowRecord.created_at.desc()).limit(limit)
        )
        return result.all()

    async def artifacts(self, workflow_id: UUID) -> Sequence[ArtifactRecord]:
        return (
            await self.session.scalars(
                select(ArtifactRecord)
                .where(ArtifactRecord.workflow_id == workflow_id)
                .order_by(ArtifactRecord.created_at)
            )
        ).all()

    async def events(
        self, workflow_id: UUID, *, limit: int | None = None
    ) -> Sequence[WorkflowEventRecord]:
        if limit is None:
            return (
                await self.session.scalars(
                    select(WorkflowEventRecord)
                    .where(WorkflowEventRecord.workflow_id == workflow_id)
                    .order_by(WorkflowEventRecord.created_at)
                )
            ).all()
        if limit < 1:
            raise ValueError("limit must be positive")
        # Keep the newest slice, then restore chronological order for the caller.
        newest = (
            await self.session.scalars(
                select(WorkflowEventRecord)
                .where(WorkflowEventRecord.workflow_id == workflow_id)
                .order_by(WorkflowEventRecord.created_at.desc(), WorkflowEventRecord.id.desc())
                .limit(limit)
            )
        ).all()
        return list(reversed(newest))

    async def add_artifact(
        self, workflow_id: UUID, artifact_type: ArtifactType, content: Any
    ) -> ArtifactRecord:
        workflow = await self.get(workflow_id)
        if workflow is None:
            raise LookupError("Workflow not found")
        validated = _ARTIFACT_ADAPTERS[artifact_type].validate_python(content)
        serialized = _ARTIFACT_ADAPTERS[artifact_type].dump_python(validated, mode="json")
        workflow.state = {**workflow.state, artifact_type.value: serialized}
        artifact = ArtifactRecord(
            workflow_id=workflow_id,
            artifact_type=artifact_type.value,
            content={"items": serialized} if isinstance(serialized, list) else serialized,
        )
        self.session.add(artifact)
        await self.session.commit()
        await self.session.refresh(artifact)
        return artifact

    async def add_event(
        self,
        workflow_id: UUID,
        event_type: str,
        payload: dict[str, Any],
        actor_id: str | None = None,
    ) -> WorkflowEventRecord:
        if await self.get(workflow_id) is None:
            raise LookupError("Workflow not found")
        event = WorkflowEventRecord(
            workflow_id=workflow_id,
            event_type=event_type,
            payload=payload,
            actor_id=actor_id,
        )
        self.session.add(event)
        await self.session.commit()
        await self.session.refresh(event)
        return event

    async def latest_artifact(
        self, workflow_id: UUID, artifact_type: ArtifactType
    ) -> ArtifactRecord | None:
        return cast(
            ArtifactRecord | None,
            await self.session.scalar(
                select(ArtifactRecord)
                .where(
                    ArtifactRecord.workflow_id == workflow_id,
                    ArtifactRecord.artifact_type == artifact_type.value,
                )
                .order_by(ArtifactRecord.created_at.desc())
                .limit(1)
            ),
        )

    async def latest_approval(self, workflow_id: UUID, gate: str) -> ApprovalRecord | None:
        return cast(
            ApprovalRecord | None,
            await self.session.scalar(
                select(ApprovalRecord)
                .where(
                    ApprovalRecord.workflow_id == workflow_id,
                    ApprovalRecord.gate == gate,
                )
                .order_by(ApprovalRecord.created_at.desc())
                .limit(1)
            ),
        )

    async def enqueue_operation(
        self,
        workflow_id: UUID,
        job_type: str,
        actor_id: str,
        payload: dict[str, Any] | None = None,
    ) -> JobRecord:
        if await self.get(workflow_id) is None:
            raise LookupError("Workflow not found")
        existing = await self.session.scalar(
            select(JobRecord).where(
                JobRecord.workflow_id == workflow_id,
                JobRecord.job_type == job_type,
                JobRecord.status.in_(("queued", "running")),
            )
        )
        if existing is not None:
            return existing
        job = JobRecord(
            workflow_id=workflow_id,
            job_type=job_type,
            payload={"workflow_id": str(workflow_id), **(payload or {})},
        )
        self.session.add(job)
        await self.session.flush()
        self.session.add(
            WorkflowEventRecord(
                workflow_id=workflow_id,
                event_type=f"{job_type}.requested",
                payload={"job_id": str(job.id)},
                actor_id=actor_id,
            )
        )
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def approve(
        self, workflow_id: UUID, gate: str, decision: str, feedback: str | None, actor_id: str
    ) -> ApprovalRecord:
        if gate not in {"test_cases", "pull_request"}:
            raise ValueError("Unsupported approval gate")
        workflow = await self.session.scalar(
            select(WorkflowRecord).where(WorkflowRecord.id == workflow_id).with_for_update()
        )
        if workflow is None:
            raise LookupError("Workflow not found")
        if workflow.status != "waiting_approval":
            raise ValueError("Workflow is not waiting for approval")
        if workflow.state.get("pending_gate") != gate:
            raise ValueError("Approval gate does not match the active workflow gate")
        active_resume = await self.session.scalar(
            select(JobRecord).where(
                JobRecord.workflow_id == workflow_id,
                JobRecord.job_type == "resume_workflow",
                JobRecord.status.in_(("queued", "running")),
            )
        )
        if active_resume is not None:
            raise ValueError("An approval resume is already queued")
        approval = ApprovalRecord(
            workflow_id=workflow_id,
            gate=gate,
            decision=decision,
            feedback=feedback,
            actor_id=actor_id,
        )
        self.session.add(approval)
        await self.session.flush()
        workflow.status = "running"
        status_key = "final_approval_status" if gate == "pull_request" else "approval_status"
        feedback_key = "final_approval_feedback" if gate == "pull_request" else "approval_feedback"
        workflow.state = {
            **workflow.state,
            status_key: decision,
            feedback_key: feedback,
            "pending_approval_id": str(approval.id),
        }
        workflow.version += 1
        resume_job = JobRecord(
            workflow_id=workflow_id,
            job_type="resume_workflow",
            payload={
                "workflow_id": str(workflow_id),
                "gate": gate,
                "decision": decision,
                "feedback": feedback,
                "approval_id": str(approval.id),
            },
        )
        self.session.add(resume_job)
        await self.session.flush()
        self.session.add(
            WorkflowEventRecord(
                workflow_id=workflow_id,
                event_type="approval.recorded",
                payload={
                    "gate": gate,
                    "decision": decision,
                    "resume_job_id": str(resume_job.id),
                },
                actor_id=actor_id,
            )
        )
        await self.session.commit()
        await self.session.refresh(approval)
        return approval

    async def cancel(
        self, workflow_id: UUID, actor_id: str, *, reason: str | None = None
    ) -> WorkflowRecord:
        """Stop a workflow and cancel any queued/running jobs for it."""
        workflow = await self.session.scalar(
            select(WorkflowRecord).where(WorkflowRecord.id == workflow_id).with_for_update()
        )
        if workflow is None:
            raise LookupError("Workflow not found")
        if workflow.status == WorkflowStatus.CANCELLED.value:
            return workflow
        if workflow.status not in {status.value for status in CANCELLABLE_WORKFLOW_STATUSES}:
            raise ValueError(f"Workflow in status {workflow.status} cannot be cancelled")
        note = (reason or "").strip()[:1000] or None
        workflow.status = WorkflowStatus.CANCELLED.value
        workflow.state = {
            **workflow.state,
            "status": WorkflowStatus.CANCELLED.value,
            "cancelled_by": actor_id,
            "cancel_reason": note,
            "pending_gate": None,
            "pending_approval_id": None,
            "current_node": None,
            "status_message": "Cancelled by operator",
        }
        workflow.version += 1
        cancelled_jobs = await self.session.execute(
            update(JobRecord)
            .where(
                JobRecord.workflow_id == workflow_id,
                JobRecord.status.in_(("queued", "running")),
            )
            .values(
                status="cancelled",
                error="Cancelled by operator",
                lease_owner=None,
                lease_expires_at=None,
            )
            .returning(JobRecord.id)
        )
        job_ids = [str(job_id) for job_id in cancelled_jobs.scalars().all()]
        self.session.add(
            WorkflowEventRecord(
                workflow_id=workflow_id,
                event_type="workflow.cancelled",
                payload={"reason": note, "cancelled_job_ids": job_ids},
                actor_id=actor_id,
            )
        )
        await self.session.commit()
        await self.session.refresh(workflow)
        return workflow

    async def retry(self, workflow_id: UUID, actor_id: str) -> WorkflowRecord:
        """Retry a failed/blocked workflow from its last successful checkpoint.

        LangGraph's checkpointer stores state after each successful node, so
        re-invoking the graph with the same thread_id resumes from the last
        checkpoint automatically — no prior LLM steps are repeated.
        """
        workflow = await self.session.scalar(
            select(WorkflowRecord).where(WorkflowRecord.id == workflow_id).with_for_update()
        )
        if workflow is None:
            raise LookupError("Workflow not found")
        if workflow.status not in {
            WorkflowStatus.FAILED.value,
            WorkflowStatus.BLOCKED.value,
        }:
            raise ValueError(
                f"Only failed or blocked workflows can be retried (current: {workflow.status})"
            )
        # Check no active job already running for this workflow
        active_job = await self.session.scalar(
            select(JobRecord).where(
                JobRecord.workflow_id == workflow_id,
                JobRecord.status.in_(("queued", "running")),
            )
        )
        if active_job is not None:
            raise ValueError("A job is already queued or running for this workflow")

        workflow.status = WorkflowStatus.RUNNING.value
        workflow.state = {
            **workflow.state,
            "status": WorkflowStatus.RUNNING.value,
            "last_error": None,
            "status_message": "Retrying from last checkpoint",
        }
        workflow.version += 1

        job = JobRecord(
            workflow_id=workflow_id,
            job_type="retry_workflow",
            payload={"workflow_id": str(workflow_id)},
        )
        self.session.add(job)
        await self.session.flush()
        self.session.add(
            WorkflowEventRecord(
                workflow_id=workflow_id,
                event_type="workflow.retried",
                payload={"job_id": str(job.id)},
                actor_id=actor_id,
            )
        )
        await self.session.commit()
        await self.session.refresh(workflow)
        return workflow


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self, job_type: str, payload: dict[str, Any], workflow_id: UUID | None = None
    ) -> JobRecord:
        job = JobRecord(job_type=job_type, payload=payload, workflow_id=workflow_id)
        self.session.add(job)
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def get(self, job_id: UUID) -> JobRecord | None:
        return await self.session.get(JobRecord, job_id)

    async def claim(self, owner: str, lease_seconds: int = 60) -> JobRecord | None:
        if not owner.strip() or len(owner) > 255:
            raise ValueError("Invalid lease owner")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 5 and 3600")
        now = datetime.now(UTC)
        await self.session.execute(
            update(JobRecord)
            .where(
                JobRecord.status == "running",
                JobRecord.lease_expires_at < now,
                JobRecord.attempts >= JobRecord.max_attempts,
            )
            .values(
                status="failed",
                error="Job lease expired after maximum attempts",
                lease_owner=None,
                lease_expires_at=None,
            )
        )
        claimable = or_(
            and_(JobRecord.status == "queued", JobRecord.available_at <= now),
            and_(JobRecord.status == "running", JobRecord.lease_expires_at < now),
        )
        job = await self.session.scalar(
            select(JobRecord)
            .where(claimable, JobRecord.attempts < JobRecord.max_attempts)
            .order_by(JobRecord.available_at, JobRecord.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            await self.session.commit()
            return None
        job.status = "running"
        job.lease_owner = owner
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.attempts += 1
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def complete(self, job_id: UUID, owner: str, result: dict[str, Any]) -> JobRecord:
        job = await self._owned_running_job(job_id, owner)
        job.status = "completed"
        job.result = result
        job.error = None
        job.lease_owner = None
        job.lease_expires_at = None
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def fail(
        self, job_id: UUID, owner: str, error: str, retry_delay_seconds: int = 5
    ) -> JobRecord:
        if not 0 <= retry_delay_seconds <= 3600:
            raise ValueError("Invalid retry delay")
        job = await self._owned_running_job(job_id, owner)
        job.error = error[:4000]
        job.lease_owner = None
        job.lease_expires_at = None
        if job.attempts < job.max_attempts:
            job.status = "queued"
            job.available_at = datetime.now(UTC) + timedelta(seconds=retry_delay_seconds)
        else:
            job.status = "failed"
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def renew(self, job_id: UUID, owner: str, lease_seconds: int = 60) -> JobRecord:
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Invalid lease duration")
        job = await self._owned_running_job(job_id, owner)
        job.lease_expires_at = datetime.now(UTC) + timedelta(seconds=lease_seconds)
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def is_cancelled(self, job_id: UUID) -> bool:
        job = await self.session.get(JobRecord, job_id)
        return job is not None and job.status == "cancelled"

    async def _owned_running_job(self, job_id: UUID, owner: str) -> JobRecord:
        job = await self.session.scalar(
            select(JobRecord).where(JobRecord.id == job_id).with_for_update()
        )
        now = datetime.now(UTC)
        if (
            job is None
            or job.status != "running"
            or job.lease_owner != owner
            or job.lease_expires_at is None
            or job.lease_expires_at <= now
        ):
            await self.session.rollback()
            raise LookupError("Job lease is missing, expired, or owned by another worker")
        return job


class PromptRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self, name: str, template: str, metadata: dict[str, Any], actor_id: str
    ) -> PromptRecord:
        latest = await self.session.scalar(
            select(PromptRecord)
            .where(PromptRecord.name == name)
            .order_by(PromptRecord.version.desc())
            .limit(1)
        )
        prompt = PromptRecord(
            name=name,
            template=template,
            metadata_=metadata,
            version=1 if latest is None else latest.version + 1,
            created_by=actor_id,
        )
        self.session.add(prompt)
        await self.session.commit()
        await self.session.refresh(prompt)
        return prompt

    async def list(self, name: str | None = None) -> Sequence[PromptRecord]:
        query = select(PromptRecord).order_by(PromptRecord.name, PromptRecord.version.desc())
        if name is not None:
            query = query.where(PromptRecord.name == name)
        return (await self.session.scalars(query)).all()
