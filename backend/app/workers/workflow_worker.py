"""Durable PostgreSQL-backed workflow worker used by docker-compose."""

import asyncio
import os
import socket
from collections.abc import Mapping
from contextlib import suppress
from typing import Any, Protocol, cast
from uuid import UUID, uuid4

from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.composition import build_workflow_components
from backend.app.core.config import Settings, get_settings
from backend.app.core.constants import WorkflowStatus
from backend.app.core.exceptions import WorkflowCancelledError
from backend.app.core.logging import configure_logging, get_logger
from backend.app.core.observability import (
    configure_observability,
    emit_event,
    get_observability_sink,
    sanitize_error,
    set_observability_sink,
    start_timer,
)
from backend.app.database.models import (
    ApprovalRecord,
    ArtifactRecord,
    ArtifactType,
    WorkflowEventRecord,
    WorkflowRecord,
)
from backend.app.database.repositories import JobRepository, WorkflowRepository
from backend.app.database.session import SessionFactory, engine
from backend.app.models.automation import GitChange, PullRequestContext
from backend.app.models.workflow import QAWorkflowState
from backend.app.services.workflow import WorkflowServices
from backend.app.workers.event_recorder import WorkflowEventRecorder
from backend.app.workflows.qa import WorkflowLimits, build_qa_workflow


class InvokableGraph(Protocol):
    async def ainvoke(self, value: object, config: Mapping[str, object]) -> dict[str, Any]: ...


_ARTIFACT_FIELDS = {
    "requirement": ArtifactType.REQUIREMENT,
    "scenarios": ArtifactType.SCENARIOS,
    "test_cases": ArtifactType.TEST_CASES,
    "test_validation": ArtifactType.TEST_VALIDATION,
    "automation_plans": ArtifactType.AUTOMATION_PLANS,
    "code_changes": ArtifactType.CODE_CHANGES,
    "code_validation": ArtifactType.CODE_VALIDATION,
    "execution_result": ArtifactType.EXECUTION_RESULT,
    "git_result": ArtifactType.GIT_RESULT,
    "pull_request": ArtifactType.PULL_REQUEST,
    "requirement_validation": ArtifactType.REQUIREMENT_VALIDATION,
    "errors": ArtifactType.ERRORS,
}


def _json_value(value: object) -> object:
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def _interrupt_gate(result: Mapping[str, object]) -> str | None:
    interrupts = result.get("__interrupt__")
    if not interrupts:
        return None
    if not isinstance(interrupts, (list, tuple)) or len(interrupts) != 1:
        raise ValueError("Workflow must expose exactly one active approval interrupt")
    interrupt_value = getattr(interrupts[0], "value", interrupts[0])
    if not isinstance(interrupt_value, Mapping):
        raise ValueError("Workflow interrupt metadata is missing")
    gate = interrupt_value.get("gate")
    if gate not in {"test_cases", "pull_request"}:
        raise ValueError("Workflow interrupt has an unsupported approval gate")
    return str(gate)


class WorkflowJobDispatcher:
    def __init__(
        self,
        graph: InvokableGraph,
        sessions: async_sessionmaker[AsyncSession],
        services: WorkflowServices | None = None,
        *,
        generation_graph: InvokableGraph | None = None,
        automation_graph: InvokableGraph | None = None,
    ) -> None:
        self._graph = graph
        self._generation_graph = generation_graph
        self._automation_graph = automation_graph
        self._sessions = sessions
        self._services = services

    def _select_graph(self, record: WorkflowRecord) -> InvokableGraph:
        """Select the correct graph based on workflow_type in initial state."""
        workflow_type = (record.state or {}).get("workflow_type")
        if workflow_type == "generation" and self._generation_graph is not None:
            return self._generation_graph
        if workflow_type == "automation" and self._automation_graph is not None:
            return self._automation_graph
        return self._graph

    async def dispatch(
        self, job_id: UUID, job_type: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        workflow_value = payload.get("workflow_id")
        try:
            workflow_id = UUID(str(workflow_value))
        except (TypeError, ValueError) as exc:
            raise ValueError("Job payload requires a valid workflow_id") from exc
        async with self._sessions() as session:
            record = await session.get(WorkflowRecord, workflow_id)
            if record is None:
                raise LookupError("Workflow not found")
            if job_type == "run_workflow":
                workflow_type = (record.state or {}).get("workflow_type")
                if workflow_type == "generation":
                    from backend.app.models.test_generation import TestGenerationState

                    invocation: object = TestGenerationState(
                        workflow_id=str(record.id),
                        ticket_id=record.ticket_id,
                        repository=record.repository,
                        automation_profile=record.automation_profile,
                        errors=[],
                    )
                elif workflow_type == "automation":
                    from backend.app.models.automation_execution import (
                        AutomationExecutionState,
                    )

                    invocation: object = AutomationExecutionState(
                        workflow_id=str(record.id),
                        repository=record.repository,
                        automation_profile=record.automation_profile,
                        excel_path=str(record.state.get("excel_path", "")),
                        target_url=record.state.get("target_url"),
                        errors=[],
                    )
                else:
                    invocation: object = QAWorkflowState(
                        workflow_id=str(record.id),
                        ticket_id=record.ticket_id,
                        repository=record.repository,
                        automation_profile=record.automation_profile,
                        errors=[],
                    )
            elif job_type == "retry_workflow":
                # Resume from the last checkpoint — pass None so LangGraph loads
                # the stored state and continues from the failed/interrupted node
                # instead of restarting the entire graph from START.
                invocation = None
            elif job_type == "resume_workflow":
                decision = payload.get("decision")
                if not isinstance(decision, str):
                    raise ValueError("Resume decision must be a string")
                gate = payload.get("gate")
                approval_value = payload.get("approval_id")
                try:
                    approval_id = UUID(str(approval_value))
                except (TypeError, ValueError) as exc:
                    raise ValueError("Resume job requires a bound approval_id") from exc
                if (
                    gate not in {"test_cases", "pull_request"}
                    or record.status != WorkflowStatus.RUNNING.value
                    or record.state.get("pending_gate") != gate
                    or record.state.get("pending_approval_id") != str(approval_id)
                ):
                    raise ValueError("Resume job does not match the active approval transition")
                approval = await session.get(ApprovalRecord, approval_id)
                if (
                    approval is None
                    or approval.workflow_id != workflow_id
                    or approval.gate != gate
                    or approval.decision != decision
                    or approval.feedback != payload.get("feedback")
                ):
                    raise ValueError("Resume job approval binding is invalid")
                invocation = Command(
                    resume={"decision": decision, "feedback": payload.get("feedback")}
                )
            elif job_type == "publish_pull_request":
                return await self._publish_pull_request(workflow_id, job_id)
            else:
                raise ValueError(f"Unsupported workflow job type: {job_type}")

        selected_graph = self._select_graph(record)
        result = await selected_graph.ainvoke(
            invocation, config={"configurable": {"thread_id": str(workflow_id)}}
        )
        await self._persist_result(
            workflow_id,
            job_id,
            result,
            consumed_gate=str(payload["gate"]) if job_type == "resume_workflow" else None,
            approval_id=(str(payload["approval_id"]) if job_type == "resume_workflow" else None),
        )
        return {"workflow_id": str(workflow_id), "status": str(result.get("status", "running"))}

    async def _persist_result(
        self,
        workflow_id: UUID,
        job_id: UUID,
        result: dict[str, Any],
        *,
        consumed_gate: str | None = None,
        approval_id: str | None = None,
    ) -> None:
        serialized = {
            key: _json_value(value) for key, value in result.items() if not key.startswith("__")
        }
        pending_gate = _interrupt_gate(result)
        interrupted = pending_gate is not None
        raw_status = serialized.get("status", WorkflowStatus.RUNNING.value)
        status = str(getattr(raw_status, "value", raw_status))
        if interrupted:
            status = WorkflowStatus.WAITING_APPROVAL.value
        async with self._sessions.begin() as session:
            workflow = await session.get(WorkflowRecord, workflow_id, with_for_update=True)
            if workflow is None:
                raise LookupError("Workflow not found while persisting result")
            already_persisted = await session.scalar(
                select(WorkflowEventRecord.id).where(
                    WorkflowEventRecord.workflow_id == workflow_id,
                    WorkflowEventRecord.payload["job_id"].astext == str(job_id),
                    WorkflowEventRecord.event_type.in_(
                        ("workflow.interrupted", "workflow.progressed")
                    ),
                )
            )
            if already_persisted is not None:
                return
            if workflow.status == WorkflowStatus.CANCELLED.value:
                # Operator stop wins over a late node result.
                return
            workflow.status = status
            consumed = dict(workflow.state.get("consumed_approvals", {}))
            if consumed_gate is not None and approval_id is not None:
                consumed[consumed_gate] = approval_id
            workflow.state = {
                **workflow.state,
                **serialized,
                "pending_gate": pending_gate,
                "pending_approval_id": None,
                "consumed_approvals": consumed,
            }
            workflow.version += 1
            for field, artifact_type in _ARTIFACT_FIELDS.items():
                content = serialized.get(field)
                if content is None or content == []:
                    continue
                session.add(
                    ArtifactRecord(
                        workflow_id=workflow_id,
                        artifact_type=artifact_type.value,
                        content={"items": content} if isinstance(content, list) else content,
                    )
                )
            session.add(
                WorkflowEventRecord(
                    workflow_id=workflow_id,
                    event_type=("workflow.interrupted" if interrupted else "workflow.progressed"),
                    payload={"job_id": str(job_id), "status": status},
                )
            )

    async def _publish_pull_request(self, workflow_id: UUID, job_id: UUID) -> dict[str, Any]:
        if self._services is None:
            raise ValueError("Pull request publishing service is unavailable")
        async with self._sessions() as session:
            repository = WorkflowRepository(session)
            workflow = await repository.get(workflow_id)
            approval = await repository.latest_approval(workflow_id, "pull_request")
            git_artifact = await repository.latest_artifact(workflow_id, ArtifactType.GIT_RESULT)
            existing = await repository.latest_artifact(workflow_id, ArtifactType.PULL_REQUEST)
            if existing is not None:
                return {"workflow_id": str(workflow_id), "status": "completed"}
            consumed = workflow.state.get("consumed_approvals", {}) if workflow is not None else {}
            if (
                workflow is None
                or approval is None
                or approval.decision != "approve"
                or consumed.get("pull_request") != str(approval.id)
                or workflow.state.get("pending_gate") is not None
                or git_artifact is None
            ):
                raise ValueError("Final approval has not been consumed by the workflow")
            git = GitChange.model_validate(git_artifact.content)
            repository_name = workflow.repository
            context = PullRequestContext.model_validate(
                {
                    "workflow_id": str(workflow_id),
                    "ticket_id": workflow.ticket_id,
                    "requirement": workflow.state.get("requirement"),
                    "test_cases": workflow.state.get("test_cases"),
                    "test_validation": workflow.state.get("test_validation"),
                    "automation_plans": workflow.state.get("automation_plans"),
                    "code_changes": workflow.state.get("code_changes"),
                    "code_validation": workflow.state.get("code_validation"),
                    "execution_result": workflow.state.get("execution_result"),
                }
            )
        pull_request = await self._services.create_pull_request(
            repository_name, git, context
        )
        await self._persist_result(
            workflow_id,
            job_id,
            {"pull_request": pull_request, "status": WorkflowStatus.COMPLETED},
        )
        return {"workflow_id": str(workflow_id), "status": "completed"}


async def _workflow_cancelled(
    sessions: async_sessionmaker[AsyncSession], workflow_id: UUID
) -> bool:
    async with sessions() as session:
        workflow = await session.get(WorkflowRecord, workflow_id)
        return workflow is not None and workflow.status == WorkflowStatus.CANCELLED.value


async def _record_progress(
    sessions: async_sessionmaker[AsyncSession], workflow_id_text: str, node: str
) -> None:
    try:
        workflow_id = UUID(workflow_id_text)
    except ValueError:
        return
    async with sessions.begin() as session:
        workflow = await session.get(WorkflowRecord, workflow_id, with_for_update=True)
        if workflow is None or workflow.status == WorkflowStatus.CANCELLED.value:
            return
        workflow.status = (
            WorkflowStatus.RUNNING.value
            if workflow.status
            in {
                WorkflowStatus.QUEUED.value,
                WorkflowStatus.RUNNING.value,
                WorkflowStatus.APPROVED.value,
            }
            else workflow.status
        )
        workflow.state = {
            **workflow.state,
            "current_node": node,
            "status_message": f"Executing {node}",
        }


async def _ensure_not_cancelled(
    sessions: async_sessionmaker[AsyncSession], workflow_id_text: str
) -> None:
    try:
        workflow_id = UUID(workflow_id_text)
    except ValueError as exc:
        raise WorkflowCancelledError("Invalid workflow id") from exc
    if await _workflow_cancelled(sessions, workflow_id):
        raise WorkflowCancelledError("Workflow was cancelled by an operator")


async def _heartbeat(
    sessions: async_sessionmaker[AsyncSession],
    job_id: UUID,
    worker_id: str,
    lease_seconds: int,
    *,
    cancel_event: asyncio.Event,
    workflow_id: UUID | None,
) -> None:
    renew_every = max(5, lease_seconds // 3)
    poll_every = min(5.0, float(renew_every))
    elapsed = 0.0
    while True:
        await asyncio.sleep(poll_every)
        elapsed += poll_every
        async with sessions() as session:
            jobs = JobRepository(session)
            if await jobs.is_cancelled(job_id):
                cancel_event.set()
                return
            if elapsed >= renew_every:
                try:
                    await jobs.renew(job_id, worker_id, lease_seconds)
                except LookupError:
                    cancel_event.set()
                    return
                elapsed = 0.0
        if workflow_id is not None and await _workflow_cancelled(sessions, workflow_id):
            cancel_event.set()
            return


async def process_claimed_job(
    *,
    dispatcher: WorkflowJobDispatcher,
    sessions: async_sessionmaker[AsyncSession],
    job_id: UUID,
    job_type: str,
    payload: dict[str, Any],
    attempts: int,
    max_attempts: int,
    worker_id: str,
    lease_seconds: int,
) -> None:
    started_at = start_timer()
    workflow_id_text = str(payload.get("workflow_id") or "") or None
    workflow_uuid: UUID | None = None
    if workflow_id_text:
        with suppress(ValueError):
            workflow_uuid = UUID(workflow_id_text)
    cancel_event = asyncio.Event()
    heartbeat = asyncio.create_task(
        _heartbeat(
            sessions,
            job_id,
            worker_id,
            lease_seconds,
            cancel_event=cancel_event,
            workflow_id=workflow_uuid,
        )
    )
    dispatch_task = asyncio.create_task(dispatcher.dispatch(job_id, job_type, payload))
    cancel_wait = asyncio.create_task(cancel_event.wait())
    try:
        if workflow_uuid is not None and await _workflow_cancelled(sessions, workflow_uuid):
            raise WorkflowCancelledError("Workflow was cancelled by an operator")
        done, _pending = await asyncio.wait(
            {dispatch_task, cancel_wait},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if cancel_wait in done and dispatch_task not in done:
            dispatch_task.cancel()
            with suppress(asyncio.CancelledError, WorkflowCancelledError, Exception):
                await dispatch_task
            raise WorkflowCancelledError("Workflow was cancelled by an operator")
        cancel_wait.cancel()
        with suppress(asyncio.CancelledError):
            await cancel_wait
        result = await dispatch_task
        async with sessions() as session:
            # Job may already be cancelled by the API; treat that as success.
            if await JobRepository(session).is_cancelled(job_id):
                return
            await JobRepository(session).complete(job_id, worker_id, result)
    except WorkflowCancelledError as exc:
        emit_event(
            "workflow.job.completed",
            started_at=started_at,
            status="cancelled",
            workflow_id=workflow_id_text,
            node=job_type,
            error=sanitize_error(exc),
        )
        return
    except Exception as exc:
        sanitized = sanitize_error(exc)
        error = sanitized["type"]
        async with sessions() as session:
            if await JobRepository(session).is_cancelled(job_id):
                emit_event(
                    "workflow.job.completed",
                    started_at=started_at,
                    status="cancelled",
                    workflow_id=workflow_id_text,
                    node=job_type,
                )
                return
            await JobRepository(session).fail(
                job_id,
                worker_id,
                error,
                retry_delay_seconds=min(300, 5 * (2 ** max(attempts - 1, 0))),
            )
        if attempts >= max_attempts and payload.get("workflow_id"):
            with suppress(ValueError):
                workflow_uuid = UUID(str(payload["workflow_id"]))
                async with sessions.begin() as session:
                    workflow = await session.get(
                        WorkflowRecord, workflow_uuid, with_for_update=True
                    )
                    if (
                        workflow is not None
                        and workflow.status != WorkflowStatus.CANCELLED.value
                    ):
                        workflow.status = WorkflowStatus.FAILED.value
                        workflow.state = {**workflow.state, "last_error": error}
                        session.add(
                            WorkflowEventRecord(
                                workflow_id=workflow_uuid,
                                event_type="workflow.failed",
                                payload={"job_id": str(job_id), "error": sanitized},
                            )
                        )
        emit_event(
            "workflow.job.completed",
            started_at=started_at,
            status="error",
            workflow_id=workflow_id_text,
            node=job_type,
            error=sanitized,
        )
        raise
    else:
        emit_event(
            "workflow.job.completed",
            started_at=started_at,
            status="success",
            workflow_id=workflow_id_text,
            node=job_type,
        )
    finally:
        heartbeat.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat


async def run_worker(settings: Settings | None = None) -> None:
    current = settings or get_settings()
    configure_logging(current.log_level)
    configure_observability(current.observability_mode)
    logger = get_logger(component="workflow_worker")
    worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"

    # Import lazily so API development/health startup never requires libpq or live credentials.
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    # Mirror workflow-scoped events into the database for the per-session log, while the
    # existing sink keeps writing structured logs to stdout.
    recorder = WorkflowEventRecorder(SessionFactory, delegate=get_observability_sink())
    set_observability_sink(recorder)
    recorder.start()

    async with AsyncPostgresSaver.from_conn_string(
        current.checkpointer_database_url
    ) as checkpointer:
        await checkpointer.setup()
        components = None
        dispatcher = None
        while True:
            async with SessionFactory() as session:
                job = await JobRepository(session).claim(worker_id, current.worker_lease_seconds)
            if job is None:
                await asyncio.sleep(current.worker_poll_seconds)
                continue
            try:
                if components is None:
                    components = build_workflow_components(current, SessionFactory)

                    async def cancellation_check(workflow_id_text: str) -> None:
                        await _ensure_not_cancelled(SessionFactory, workflow_id_text)

                    async def progress_callback(workflow_id_text: str, node: str) -> None:
                        await _record_progress(SessionFactory, workflow_id_text, node)

                    graph = build_qa_workflow(
                        agents=components.agents,
                        services=components.services,
                        limits=WorkflowLimits(
                            test_generation_attempts=current.max_workflow_retries,
                            code_fix_attempts=current.max_code_fix_attempts,
                        ),
                        checkpointer=checkpointer,
                        cancellation_check=cancellation_check,
                        progress_callback=progress_callback,
                    )

                    # Phase 1: Test Generation workflow
                    from backend.app.agents.automation_candidacy import (
                        AutomationCandidacyAgent,
                    )
                    from backend.app.agents.deduplication import DeduplicationAgent

                    # Reuse the same LLM provider the QA agents use.
                    from backend.app.composition import _build_llm_provider
                    from backend.app.prompts.loader import PromptLoader
                    from backend.app.services.excel_export import ExcelExportService
                    from backend.app.workflows.test_generation import (
                        TestGenerationAgents,
                        TestGenerationLimits,
                        build_test_generation_workflow,
                    )

                    llm_provider = _build_llm_provider(current)
                    prompts = PromptLoader()

                    generation_agents = TestGenerationAgents(
                        requirement=components.agents.requirement,
                        scenarios=components.agents.scenarios,
                        test_cases=components.agents.test_cases,
                        review=components.agents.review,
                        deduplication=DeduplicationAgent(llm_provider, prompts),
                        candidacy=AutomationCandidacyAgent(llm_provider, prompts),
                        requirement_validation=components.agents.requirement_validation,
                    )
                    generation_graph = build_test_generation_workflow(
                        agents=generation_agents,
                        services=components.services,
                        excel_export=ExcelExportService(current.repository_workspace_root),
                        limits=TestGenerationLimits(
                            test_generation_attempts=current.max_workflow_retries,
                        ),
                        checkpointer=checkpointer,
                        cancellation_check=cancellation_check,
                        progress_callback=progress_callback,
                    )

                    # Phase 2: Automation Execution workflow
                    from backend.app.services.excel_import import ExcelImportService
                    from backend.app.workflows.automation_execution import (
                        AutomationExecutionAgents,
                        AutomationExecutionLimits,
                        build_automation_execution_workflow,
                    )

                    automation_agents = AutomationExecutionAgents(
                        planning=components.agents.planning,
                        generation=components.agents.generation,
                        code_review=components.agents.code_review,
                        workspace_generation=components.agents.workspace_generation,
                    )
                    automation_graph = build_automation_execution_workflow(
                        agents=automation_agents,
                        services=components.services,
                        excel_import=ExcelImportService(),
                        limits=AutomationExecutionLimits(
                            code_fix_attempts=current.max_code_fix_attempts,
                        ),
                        checkpointer=checkpointer,
                        cancellation_check=cancellation_check,
                        progress_callback=progress_callback,
                    )

                    dispatcher = WorkflowJobDispatcher(
                        cast(InvokableGraph, graph),
                        SessionFactory,
                        components.services,
                        generation_graph=cast(InvokableGraph, generation_graph),
                        automation_graph=cast(InvokableGraph, automation_graph),
                    )
                assert dispatcher is not None
                await process_claimed_job(
                    dispatcher=dispatcher,
                    sessions=SessionFactory,
                    job_id=job.id,
                    job_type=job.job_type,
                    payload=job.payload,
                    attempts=job.attempts,
                    max_attempts=job.max_attempts,
                    worker_id=worker_id,
                    lease_seconds=current.worker_lease_seconds,
                )
            except Exception:
                logger.error(
                    "workflow_job_dispatch_failed",
                    job_id=str(job.id),
                    workflow_id=str(job.workflow_id) if job.workflow_id else None,
                    attempt=job.attempts,
                )


async def _main() -> None:
    try:
        await run_worker()
    finally:
        await _shutdown_event_recorder()
        await engine.dispose()


async def _shutdown_event_recorder() -> None:
    """Flush any buffered session-log events before the process exits."""
    sink = get_observability_sink()
    if isinstance(sink, WorkflowEventRecorder):
        await sink.stop()


if __name__ == "__main__":
    asyncio.run(_main())
