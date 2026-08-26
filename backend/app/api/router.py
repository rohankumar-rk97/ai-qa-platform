from collections.abc import Sequence
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.schemas import (
    ApprovalCreate,
    ApprovalResponse,
    ArtifactResponse,
    AutomationResponse,
    DebugArtifactSummary,
    DebugEventEntry,
    DebugStateContext,
    DebugWorkflowError,
    DiffResponse,
    EventResponse,
    JobCreate,
    JobResponse,
    LogEntry,
    LogListResponse,
    PromptCreate,
    PromptResponse,
    WorkflowCancelRequest,
    WorkflowCreate,
    WorkflowDebugBundle,
    WorkflowDetail,
    WorkflowStatusResponse,
    WorkflowSummary,
)
from backend.app.composition import build_automation_surface_agent
from backend.app.core.config import Settings, get_settings
from backend.app.core.constants import WorkflowStatus
from backend.app.core.exceptions import ConfigurationError, IntegrationError
from backend.app.core.security import Principal, current_principal, require_role
from backend.app.database.models import (
    ArtifactRecord,
    ArtifactType,
    WorkflowEventRecord,
    WorkflowRecord,
)
from backend.app.database.repositories import JobRepository, PromptRepository, WorkflowRepository
from backend.app.database.session import get_session
from backend.app.models.common import ApprovalDecision
from backend.app.models.progress import WorkflowProgress
from backend.app.models.testcase import TestCase
from backend.app.services.progress import build_progress
from backend.app.services.ticket_repository import resolve_repository_for_ticket

router = APIRouter(prefix="/api/v1")
Session = Annotated[AsyncSession, Depends(get_session)]
Authenticated = Annotated[Principal, Depends(current_principal)]


def _artifact_map(records: Sequence[ArtifactRecord]) -> dict[str, object]:
    result: dict[str, object] = {}
    for record in records:
        artifact_type = record.artifact_type
        content: object = record.content
        if isinstance(content, dict) and set(content) == {"items"}:
            content = content["items"]
        result[artifact_type] = content
    return result


def _build_progress_state(
    record: WorkflowRecord, artifacts: Sequence[ArtifactRecord]
) -> "QAWorkflowState":
    """Reconstruct a minimal QAWorkflowState for the progress builder.

    This merges the workflow record's state dict with typed artifacts to produce
    a state object that build_progress() can interpret. Fields that are missing
    from the persisted state default to None/empty via the model defaults.
    """
    from backend.app.models.workflow import QAWorkflowState

    merged = dict(record.state)
    for artifact in artifacts:
        content = artifact.content
        if isinstance(content, dict) and set(content) == {"items"}:
            content = content["items"]
        # Map artifact types to QAWorkflowState field names.
        field_map: dict[str, str] = {
            ArtifactType.REQUIREMENT.value: "requirement",
            ArtifactType.SCENARIOS.value: "scenarios",
            ArtifactType.TEST_CASES.value: "test_cases",
            ArtifactType.TEST_VALIDATION.value: "test_validation",
            ArtifactType.AUTOMATION_PLANS.value: "automation_plans",
            ArtifactType.CODE_CHANGES.value: "code_changes",
            ArtifactType.CODE_VALIDATION.value: "code_validation",
            ArtifactType.EXECUTION_RESULT.value: "execution_result",
            ArtifactType.GIT_RESULT.value: "git_result",
            ArtifactType.PULL_REQUEST.value: "pull_request",
            ArtifactType.ERRORS.value: "errors",
        }
        field_name = field_map.get(artifact.artifact_type)
        if field_name:
            merged[field_name] = content

    # Ensure required fields have values.
    merged.setdefault("workflow_id", str(record.id))
    merged.setdefault("ticket_id", record.ticket_id)
    merged.setdefault("repository", record.repository)
    merged.setdefault("automation_profile", record.automation_profile)
    merged.setdefault("status", record.status)

    return QAWorkflowState.model_validate(merged)


async def _workflow_detail(
    repository: WorkflowRepository, record: WorkflowRecord
) -> WorkflowDetail:
    artifacts = _artifact_map(await repository.artifacts(record.id))
    state = {**record.state, **artifacts}
    return WorkflowDetail(
        id=record.id,
        ticket_id=record.ticket_id,
        repository=record.repository,
        automation_profile=record.automation_profile,
        status=record.status,
        requirement=state.get(ArtifactType.REQUIREMENT.value),
        requirement_validation=state.get(ArtifactType.REQUIREMENT_VALIDATION.value),
        test_cases=state.get(ArtifactType.TEST_CASES.value, []),
        test_validation=state.get(ArtifactType.TEST_VALIDATION.value),
        approval_status=state.get("approval_status"),
        approval_feedback=state.get("approval_feedback"),
        automation_plans=state.get(ArtifactType.AUTOMATION_PLANS.value, []),
        code_changes=state.get(ArtifactType.CODE_CHANGES.value, []),
        code_validation=state.get(ArtifactType.CODE_VALIDATION.value),
        execution_result=state.get(ArtifactType.EXECUTION_RESULT.value),
        pull_request=state.get(ArtifactType.PULL_REQUEST.value),
        errors=state.get(ArtifactType.ERRORS.value, []),
    )


async def _required_workflow(repository: WorkflowRepository, workflow_id: UUID) -> WorkflowRecord:
    record = await repository.get(workflow_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return record


def _summary(record: WorkflowRecord) -> WorkflowSummary:
    state = record.state
    test_cases = state.get("test_cases", [])
    pull_request = state.get("pull_request")
    return WorkflowSummary(
        id=record.id,
        ticket_id=record.ticket_id,
        repository=record.repository,
        automation_profile=record.automation_profile,
        status=record.status,
        workflow_type=state.get("workflow_type"),
        test_case_count=len(test_cases) if isinstance(test_cases, list) else 0,
        has_automation=bool(state.get("automation_plans") or state.get("code_changes")),
        pull_request_url=(
            str(pull_request.get("url"))
            if isinstance(pull_request, dict) and pull_request.get("url")
            else None
        ),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def ensure_allowed_repository(repository: str, settings: Settings) -> None:
    allowed = list(settings.azure_repos_allowed_repositories)
    if not allowed:
        try:
            from backend.app.catalog import load_catalog

            allowed = load_catalog(settings.qa_catalog_path).allowed_repositories()
        except Exception:
            allowed = []
    if not allowed:
        if settings.app_env.value not in {"development", "test"}:
            raise HTTPException(status_code=403, detail="No repositories are configured")
        return
    if repository.casefold() not in {item.casefold() for item in allowed}:
        raise HTTPException(status_code=403, detail="Repository is not allowlisted")


def _ticket_lookup_status(exc: IntegrationError) -> int:
    if exc.status_code == 404:
        return status.HTTP_404_NOT_FOUND
    return status.HTTP_502_BAD_GATEWAY


def _ticket_lookup_detail(exc: IntegrationError, ticket_id: str) -> str:
    if exc.status_code == 404:
        return (
            f"Work item {ticket_id} was not found in the configured Azure DevOps "
            "organization, or the credential cannot read it."
        )
    if exc.status_code in {401, 403}:
        return "Azure DevOps rejected the configured credential."
    return "Azure DevOps could not be reached to resolve the work item."


@router.post("/workflows", response_model=WorkflowSummary, status_code=status.HTTP_201_CREATED)
async def create_workflow(
    request: WorkflowCreate,
    session: Session,
    principal: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
) -> WorkflowSummary:
    try:
        resolved = await resolve_repository_for_ticket(
            settings,
            request.ticket_id,
            explicit_repository=request.repository,
            surface_agent=build_automation_surface_agent(settings),
        )
    except ConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except IntegrationError as exc:
        raise HTTPException(
            status_code=_ticket_lookup_status(exc),
            detail=_ticket_lookup_detail(exc, request.ticket_id),
        ) from exc

    ensure_allowed_repository(resolved.repository, settings)
    profile = (
        request.automation_profile
        or resolved.automation_profile_hint
        or "python-pytest-playwright-voya"
    )
    initial_state: dict[str, object] = {}
    if resolved.source_kind or resolved.dev_repo:
        initial_state["resolved_from_git"] = {
            "dev_repo": resolved.dev_repo,
            "product": resolved.component_product,
            "source_kind": resolved.source_kind,
            "source_identifier": resolved.source_identifier,
            "connection_id": resolved.connection_id,
            "surface": resolved.surface,
            "selection_reason": resolved.selection_reason,
            "alternative_repositories": list(resolved.alternative_repositories),
        }
    record = await WorkflowRepository(session).create(
        request.ticket_id,
        resolved.repository,
        profile,
        principal.subject,
        initial_state=initial_state or None,
    )
    return _summary(record)


@router.get("/workflows", response_model=list[WorkflowSummary])
async def list_workflows(
    session: Session,
    _: Authenticated,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[WorkflowSummary]:
    records = await WorkflowRepository(session).list(limit)
    return [_summary(item) for item in records]


@router.get("/workflows/{workflow_id}", response_model=WorkflowDetail)
async def get_workflow(workflow_id: UUID, session: Session, _: Authenticated) -> WorkflowDetail:
    repository = WorkflowRepository(session)
    record = await _required_workflow(repository, workflow_id)
    return await _workflow_detail(repository, record)


@router.get("/workflows/{workflow_id}/status", response_model=WorkflowStatusResponse)
async def get_workflow_status(
    workflow_id: UUID, session: Session, _: Authenticated
) -> WorkflowStatusResponse:
    repository = WorkflowRepository(session)
    record = await _required_workflow(repository, workflow_id)
    return WorkflowStatusResponse(
        id=record.id,
        status=record.status,
        node=record.state.get("current_node"),
        message=record.state.get("status_message"),
        updated_at=record.updated_at,
    )


@router.get("/workflows/{workflow_id}/progress", response_model=WorkflowProgress)
async def get_workflow_progress(
    workflow_id: UUID, session: Session, _: Authenticated
) -> WorkflowProgress:
    """Structured progress timeline for UI rendering.

    Returns each pipeline step with its status, summary, and metrics so the
    frontend can render a visual timeline without interpreting raw state.
    """
    repository = WorkflowRepository(session)
    record = await _required_workflow(repository, workflow_id)
    state = _build_progress_state(record, await repository.artifacts(record.id))
    return build_progress(state, current_node=record.state.get("current_node"))


@router.get("/workflows/{workflow_id}/test-cases", response_model=list[TestCase])
async def get_workflow_test_cases(
    workflow_id: UUID, session: Session, _: Authenticated
) -> list[TestCase]:
    repository = WorkflowRepository(session)
    record = await _required_workflow(repository, workflow_id)
    detail = await _workflow_detail(repository, record)
    return detail.test_cases


@router.post("/workflows/{workflow_id}/approve", response_model=WorkflowDetail)
async def approve_workflow(
    workflow_id: UUID,
    request: ApprovalCreate,
    session: Session,
    principal: Annotated[Principal, Depends(require_role("qa.approver"))],
) -> WorkflowDetail:
    repository = WorkflowRepository(session)
    try:
        await repository.approve(
            workflow_id, request.gate, request.decision.value, request.feedback, principal.subject
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return await _workflow_detail(repository, await _required_workflow(repository, workflow_id))


@router.post("/workflows/{workflow_id}/reject", response_model=WorkflowDetail)
async def reject_workflow(
    workflow_id: UUID,
    request: ApprovalCreate,
    session: Session,
    principal: Annotated[Principal, Depends(require_role("qa.approver"))],
) -> WorkflowDetail:
    if request.decision not in {
        ApprovalDecision.REJECT,
        ApprovalDecision.REQUEST_CHANGES,
    }:
        raise HTTPException(status_code=422, detail="Reject endpoint requires a reject decision")
    repository = WorkflowRepository(session)
    try:
        await repository.approve(
            workflow_id, request.gate, request.decision.value, request.feedback, principal.subject
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return await _workflow_detail(repository, await _required_workflow(repository, workflow_id))


@router.post("/workflows/{workflow_id}/cancel", response_model=WorkflowDetail)
async def cancel_workflow(
    workflow_id: UUID,
    session: Session,
    principal: Annotated[Principal, Depends(require_role("qa.operator"))],
    request: Annotated[WorkflowCancelRequest | None, Body()] = None,
) -> WorkflowDetail:
    """Stop a queued/running/waiting workflow so the operator can change inputs."""
    repository = WorkflowRepository(session)
    reason = request.reason if request is not None else None
    try:
        await repository.cancel(workflow_id, principal.subject, reason=reason)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return await _workflow_detail(repository, await _required_workflow(repository, workflow_id))


@router.post("/workflows/{workflow_id}/retry", response_model=WorkflowDetail)
async def retry_workflow(
    workflow_id: UUID,
    session: Session,
    principal: Annotated[Principal, Depends(require_role("qa.operator"))],
) -> WorkflowDetail:
    """Retry a failed/blocked workflow from its last successful step.

    LangGraph resumes from the last checkpoint — prior LLM calls are not repeated.
    """
    repository = WorkflowRepository(session)
    try:
        await repository.retry(workflow_id, principal.subject)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return await _workflow_detail(repository, await _required_workflow(repository, workflow_id))


@router.get("/workflows/{workflow_id}/automation", response_model=AutomationResponse)
async def get_workflow_automation(
    workflow_id: UUID, session: Session, _: Authenticated
) -> AutomationResponse:
    repository = WorkflowRepository(session)
    detail = await _workflow_detail(repository, await _required_workflow(repository, workflow_id))
    return AutomationResponse(
        workflow_id=workflow_id,
        plans=detail.automation_plans,
        code_changes=detail.code_changes,
        code_validation=detail.code_validation,
        execution_result=detail.execution_result,
    )


@router.get("/workflows/{workflow_id}/diff", response_model=DiffResponse)
async def get_workflow_diff(workflow_id: UUID, session: Session, _: Authenticated) -> DiffResponse:
    repository = WorkflowRepository(session)
    detail = await _workflow_detail(repository, await _required_workflow(repository, workflow_id))
    git_artifact = await repository.latest_artifact(workflow_id, ArtifactType.GIT_RESULT)
    git_result = git_artifact.content if git_artifact is not None else {}
    return DiffResponse(
        workflow_id=workflow_id,
        branch=git_result.get("branch"),
        unified_diff=str(git_result.get("diff", "")),
        files_changed=[change.path for change in detail.code_changes],
        lines_added=sum(change.lines_added for change in detail.code_changes),
        lines_removed=sum(change.lines_removed for change in detail.code_changes),
    )


@router.post("/workflows/{workflow_id}/create-pr", response_model=WorkflowDetail)
async def create_workflow_pull_request(
    workflow_id: UUID,
    session: Session,
    principal: Annotated[Principal, Depends(require_role("qa.operator"))],
) -> WorkflowDetail:
    repository = WorkflowRepository(session)
    record = await _required_workflow(repository, workflow_id)
    if record.status == WorkflowStatus.CANCELLED.value:
        raise HTTPException(
            status_code=409, detail="Cancelled workflows cannot create pull requests"
        )
    existing_pr = await repository.latest_artifact(workflow_id, ArtifactType.PULL_REQUEST)
    if existing_pr is not None:
        return await _workflow_detail(repository, record)
    final_approval = await repository.latest_approval(workflow_id, "pull_request")
    consumed = record.state.get("consumed_approvals", {})
    if (
        final_approval is None
        or final_approval.decision != ApprovalDecision.APPROVE.value
        or not isinstance(consumed, dict)
        or consumed.get("pull_request") != str(final_approval.id)
        or record.state.get("pending_gate") is not None
    ):
        raise HTTPException(
            status_code=409,
            detail="A bound final approval must be consumed by the workflow",
        )
    code_validation = await repository.latest_artifact(workflow_id, ArtifactType.CODE_VALIDATION)
    execution = await repository.latest_artifact(workflow_id, ArtifactType.EXECUTION_RESULT)
    git_result = await repository.latest_artifact(workflow_id, ArtifactType.GIT_RESULT)
    if (
        code_validation is None
        or code_validation.content.get("passed") is not True
        or execution is None
        or execution.content.get("exit_code") != 0
        or execution.content.get("timed_out") is True
        or execution.content.get("failed_tests")
        or git_result is None
        or not git_result.content.get("commit_sha")
        or not git_result.content.get("remote_url")
    ):
        raise HTTPException(
            status_code=409,
            detail="Successful validation, execution, and Git artifacts are required",
        )
    await repository.enqueue_operation(workflow_id, "publish_pull_request", principal.subject)
    return await _workflow_detail(repository, record)


@router.get("/workflows/{workflow_id}/artifacts", response_model=list[ArtifactResponse])
async def list_artifacts(
    workflow_id: UUID, session: Session, _: Authenticated
) -> list[ArtifactResponse]:
    records = await WorkflowRepository(session).artifacts(workflow_id)
    return [ArtifactResponse.model_validate(item) for item in records]


@router.get("/workflows/{workflow_id}/events", response_model=list[EventResponse])
async def list_events(
    workflow_id: UUID,
    session: Session,
    _: Authenticated,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[EventResponse]:
    """Chronological event log for one workflow, newest `limit` entries."""
    records = await WorkflowRepository(session).events(workflow_id, limit=limit)
    return [EventResponse.model_validate(item) for item in records]


@router.post(
    "/workflows/{workflow_id}/approvals",
    response_model=ApprovalResponse,
    status_code=status.HTTP_201_CREATED,
)
async def record_approval(
    workflow_id: UUID,
    request: ApprovalCreate,
    session: Session,
    principal: Annotated[Principal, Depends(require_role("qa.approver"))],
) -> ApprovalResponse:
    try:
        record = await WorkflowRepository(session).approve(
            workflow_id,
            request.gate,
            request.decision.value,
            request.feedback,
            principal.subject,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ApprovalResponse.model_validate(record)


@router.post("/jobs", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_job(
    request: JobCreate,
    session: Session,
    _: Annotated[Principal, Depends(require_role("qa.admin"))],
) -> JobResponse:
    record = await JobRepository(session).create(
        request.job_type, request.payload, request.workflow_id
    )
    return JobResponse.model_validate(record)


@router.get("/jobs/{job_id}", response_model=JobResponse)
async def get_job(job_id: UUID, session: Session, _: Authenticated) -> JobResponse:
    record = await JobRepository(session).get(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobResponse.model_validate(record)


@router.post("/prompts", response_model=PromptResponse, status_code=status.HTTP_201_CREATED)
async def create_prompt(
    request: PromptCreate,
    session: Session,
    principal: Annotated[Principal, Depends(require_role("qa.admin"))],
) -> PromptResponse:
    record = await PromptRepository(session).create(
        request.name, request.template, request.metadata, principal.subject
    )
    return PromptResponse.model_validate(record)


@router.get("/prompts", response_model=list[PromptResponse])
async def list_prompts(
    session: Session, _: Authenticated, name: str | None = None
) -> list[PromptResponse]:
    records = await PromptRepository(session).list(name)
    return [PromptResponse.model_validate(item) for item in records]


# ─── API Logs (cross-workflow event browser) ─────────────────────────────────


@router.get("/logs", response_model=LogListResponse)
async def list_logs(
    session: Session,
    _: Authenticated,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
    status_filter: Annotated[str | None, Query(alias="status", max_length=32)] = None,
    workflow_id: Annotated[UUID | None, Query()] = None,
    node: Annotated[str | None, Query(max_length=128)] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    from_date: Annotated[datetime | None, Query(alias="from")] = None,
    to_date: Annotated[datetime | None, Query(alias="to")] = None,
) -> LogListResponse:
    """Cross-workflow event log with pagination and filters for debugging."""
    from sqlalchemy import String as SAString
    from sqlalchemy import cast, func

    query = select(WorkflowEventRecord).join(
        WorkflowRecord, WorkflowEventRecord.workflow_id == WorkflowRecord.id
    )
    count_query = select(func.count(WorkflowEventRecord.id)).join(
        WorkflowRecord, WorkflowEventRecord.workflow_id == WorkflowRecord.id
    )

    # Apply filters
    if event_type:
        query = query.where(WorkflowEventRecord.event_type == event_type)
        count_query = count_query.where(WorkflowEventRecord.event_type == event_type)
    if status_filter:
        query = query.where(
            WorkflowEventRecord.payload["status"].astext == status_filter
        )
        count_query = count_query.where(
            WorkflowEventRecord.payload["status"].astext == status_filter
        )
    if workflow_id:
        query = query.where(WorkflowEventRecord.workflow_id == workflow_id)
        count_query = count_query.where(WorkflowEventRecord.workflow_id == workflow_id)
    if node:
        query = query.where(WorkflowEventRecord.payload["node"].astext == node)
        count_query = count_query.where(WorkflowEventRecord.payload["node"].astext == node)
    if search:
        like_pattern = f"%{search}%"
        query = query.where(
            cast(WorkflowEventRecord.payload, SAString).ilike(like_pattern)
        )
        count_query = count_query.where(
            cast(WorkflowEventRecord.payload, SAString).ilike(like_pattern)
        )
    if from_date:
        query = query.where(WorkflowEventRecord.created_at >= from_date)
        count_query = count_query.where(WorkflowEventRecord.created_at >= from_date)
    if to_date:
        query = query.where(WorkflowEventRecord.created_at <= to_date)
        count_query = count_query.where(WorkflowEventRecord.created_at <= to_date)

    total = await session.scalar(count_query) or 0

    offset = (page - 1) * page_size
    records = (
        await session.scalars(
            query.order_by(WorkflowEventRecord.created_at.desc())
            .offset(offset)
            .limit(page_size)
            .options()
        )
    ).all()

    # Build enriched log entries by joining with workflow ticket_id
    workflow_ids = {r.workflow_id for r in records}
    ticket_map: dict[UUID, str] = {}
    if workflow_ids:
        workflows = (
            await session.scalars(
                select(WorkflowRecord).where(WorkflowRecord.id.in_(workflow_ids))
            )
        ).all()
        ticket_map = {w.id: w.ticket_id for w in workflows}

    items: list[LogEntry] = []
    for record in records:
        payload = record.payload or {}
        error_data = payload.get("error") if isinstance(payload, dict) else None
        items.append(
            LogEntry(
                id=record.id,
                workflow_id=record.workflow_id,
                ticket_id=ticket_map.get(record.workflow_id, ""),
                event_type=record.event_type,
                node=payload.get("node") if isinstance(payload, dict) else None,
                status=payload.get("status") if isinstance(payload, dict) else None,
                error_type=(
                    error_data.get("type") if isinstance(error_data, dict) else None
                ),
                error_message=(
                    error_data.get("message") if isinstance(error_data, dict) else None
                ),
                duration_ms=payload.get("duration_ms") if isinstance(payload, dict) else None,
                agent=payload.get("agent") if isinstance(payload, dict) else None,
                model=payload.get("model") if isinstance(payload, dict) else None,
                payload=payload if isinstance(payload, dict) else {},
                actor_id=record.actor_id,
                created_at=record.created_at,
            )
        )

    return LogListResponse(items=items, total=total, page=page, page_size=page_size)


@router.get("/logs/event-types", response_model=list[str])
async def list_log_event_types(session: Session, _: Authenticated) -> list[str]:
    """Return distinct event types for filter dropdowns."""
    from sqlalchemy import distinct

    results = (
        await session.scalars(
            select(distinct(WorkflowEventRecord.event_type)).order_by(
                WorkflowEventRecord.event_type
            )
        )
    ).all()
    return list(results)


@router.get("/logs/{workflow_id}/debug", response_model=WorkflowDebugBundle)
async def get_workflow_debug(
    workflow_id: UUID, session: Session, _: Authenticated
) -> WorkflowDebugBundle:
    """Rich debugging view for a single workflow: events, artifacts, errors, state."""
    repository = WorkflowRepository(session)
    record = await repository.get(workflow_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Workflow not found")

    # Fetch all events for this workflow
    event_records = await repository.events(workflow_id)

    # Fetch key artifacts for debugging
    artifacts = await repository.artifacts(workflow_id)
    execution_artifact = None
    validation_artifact = None
    errors_artifact = None

    for art in artifacts:
        if art.artifact_type == ArtifactType.EXECUTION_RESULT.value:
            execution_artifact = DebugArtifactSummary(
                artifact_type=art.artifact_type,
                created_at=art.created_at,
                content=art.content,
            )
        elif art.artifact_type == ArtifactType.CODE_VALIDATION.value:
            validation_artifact = DebugArtifactSummary(
                artifact_type=art.artifact_type,
                created_at=art.created_at,
                content=art.content,
            )
        elif art.artifact_type == ArtifactType.ERRORS.value:
            errors_artifact = DebugArtifactSummary(
                artifact_type=art.artifact_type,
                created_at=art.created_at,
                content=art.content,
            )

    # Build enriched event timeline
    events: list[DebugEventEntry] = []
    total_duration_ms = 0.0
    total_tokens = 0
    error_count = 0
    llm_call_count = 0

    for ev in event_records:
        payload = ev.payload or {}
        error_data = payload.get("error") if isinstance(payload, dict) else None
        token_data = payload.get("token_usage") if isinstance(payload, dict) else None
        duration = payload.get("duration_ms") if isinstance(payload, dict) else None
        ev_status = payload.get("status") if isinstance(payload, dict) else None

        if isinstance(duration, (int, float)):
            total_duration_ms += duration

        if isinstance(token_data, dict):
            total_tokens += token_data.get("total_tokens", 0)

        if ev_status == "error":
            error_count += 1

        if ev.event_type == "llm.completed":
            llm_call_count += 1

        events.append(
            DebugEventEntry(
                id=ev.id,
                event_type=ev.event_type,
                node=payload.get("node") if isinstance(payload, dict) else None,
                status=ev_status,
                duration_ms=duration if isinstance(duration, (int, float)) else None,
                agent=payload.get("agent") if isinstance(payload, dict) else None,
                model=payload.get("model") if isinstance(payload, dict) else None,
                token_usage=(
                    token_data if isinstance(token_data, dict) else None
                ),
                error=(
                    error_data if isinstance(error_data, dict) else None
                ),
                created_at=ev.created_at,
            )
        )

    # Extract structured errors from workflow state
    workflow_errors: list[DebugWorkflowError] = []
    state = record.state or {}
    raw_errors = state.get("errors", [])
    if isinstance(raw_errors, list):
        for err in raw_errors:
            if isinstance(err, dict):
                workflow_errors.append(
                    DebugWorkflowError(
                        code=err.get("code", "unknown"),
                        message=err.get("message", ""),
                        node=err.get("node"),
                        severity=err.get("severity", "error"),
                        retryable=err.get("retryable", False),
                        occurred_at=err.get("occurred_at"),
                    )
                )

    # State context snapshot
    state_context = DebugStateContext(
        current_node=state.get("current_node"),
        status=record.status,
        pending_gate=state.get("pending_gate"),
        code_fix_attempt=state.get("code_fix_attempt"),
        last_error=state.get("last_error"),
        approval_status=state.get("approval_status"),
    )

    return WorkflowDebugBundle(
        workflow_id=record.id,
        ticket_id=record.ticket_id,
        repository=record.repository,
        automation_profile=record.automation_profile,
        status=record.status,
        created_at=record.created_at,
        updated_at=record.updated_at,
        events=events,
        execution_result=execution_artifact,
        code_validation=validation_artifact,
        errors_artifact=errors_artifact,
        workflow_errors=workflow_errors,
        state_context=state_context,
        total_events=len(events),
        total_duration_ms=round(total_duration_ms, 1),
        total_tokens=total_tokens,
        error_count=error_count,
        llm_call_count=llm_call_count,
    )
