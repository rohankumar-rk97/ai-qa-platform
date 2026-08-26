"""Phase 1 (Test Generation) and Phase 2 (Automation Execution) API endpoints.

These routes support the split-phase frontend where test case generation
(Phase 1) produces an Excel artifact that can be consumed by automation
execution (Phase 2).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.schemas import ApiModel
from backend.app.composition import build_automation_surface_agent
from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ConfigurationError, IntegrationError
from backend.app.core.security import Principal, current_principal
from backend.app.database.models import WorkflowRecord
from backend.app.database.repositories import WorkflowRepository
from backend.app.database.session import get_session
from backend.app.models.automation import AutomationPlan, CodeChange, PullRequest
from backend.app.models.candidacy import AutomationCandidacyResult
from backend.app.models.common import ApprovalDecision
from backend.app.models.deduplication import DeduplicationResult
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.testcase import TestCase
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
    TestCaseValidationResult,
)
from backend.app.services.ticket_repository import resolve_repository_for_ticket

router = APIRouter(prefix="/api/v1/workflows")
Session = Annotated[AsyncSession, Depends(get_session)]
Authenticated = Annotated[Principal, Depends(current_principal)]


# ─── Request / Response Schemas ──────────────────────────────────────────────


class CreateTestGenerationRequest(ApiModel):
    ticket_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    repository: str | None = Field(default=None, max_length=512)
    automation_profile: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("repository")
    @classmethod
    def valid_repository(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if cleaned.startswith(("/", "~")) or ".." in cleaned.split("/"):
            raise ValueError("repository must be a configured repository name or URL")
        return cleaned


class TestGenerationDetail(ApiModel):
    id: UUID
    ticket_id: str
    repository: str
    automation_profile: str
    status: str
    requirement: Requirement | None = None
    requirement_validation: RequirementValidationResult | None = None
    test_cases: list[TestCase] = Field(default_factory=list)
    test_validation: TestCaseValidationResult | None = None
    dedup_results: list[DeduplicationResult] = Field(default_factory=list)
    candidacy_results: list[AutomationCandidacyResult] = Field(default_factory=list)
    approval_status: ApprovalDecision | None = None
    excel_path: str | None = None
    errors: list[dict[str, Any]] = Field(default_factory=list)


class AutomationExecutionDetail(ApiModel):
    id: UUID
    repository: str
    automation_profile: str
    status: str
    test_cases: list[TestCase] = Field(default_factory=list)
    automation_candidates: list[TestCase] = Field(default_factory=list)
    automation_plans: list[AutomationPlan] = Field(default_factory=list)
    code_changes: list[CodeChange] = Field(default_factory=list)
    code_validation: CodeValidationResult | None = None
    execution_result: ExecutionResult | None = None
    dom_snapshots: list[dict[str, Any]] = Field(default_factory=list)
    pull_request: PullRequest | None = None
    final_approval_status: ApprovalDecision | None = None
    errors: list[dict[str, Any]] = Field(default_factory=list)


# ─── Helpers ─────────────────────────────────────────────────────────────────


def _ensure_allowed_repository(repository: str, settings: Settings) -> None:
    """Validate repository is in allowlist (reuses logic from main router)."""
    from backend.app.api.router import ensure_allowed_repository

    ensure_allowed_repository(repository, settings)


async def _required_workflow(
    session: AsyncSession, workflow_id: UUID
) -> WorkflowRecord:
    record = await session.get(WorkflowRecord, workflow_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow {workflow_id} not found",
        )
    return record


def _extract_state_field(state: dict[str, Any], field: str) -> Any:
    """Safely extract a field from the persisted state dict."""
    return state.get(field)


def _build_test_generation_detail(record: WorkflowRecord) -> TestGenerationDetail:
    """Build TestGenerationDetail from a WorkflowRecord."""
    state = record.state or {}
    return TestGenerationDetail(
        id=record.id,
        ticket_id=record.ticket_id,
        repository=record.repository,
        automation_profile=record.automation_profile,
        status=record.status,
        requirement=_extract_state_field(state, "requirement"),
        requirement_validation=_extract_state_field(state, "requirement_validation"),
        test_cases=_extract_state_field(state, "test_cases") or [],
        test_validation=_extract_state_field(state, "test_validation"),
        dedup_results=_extract_state_field(state, "dedup_results") or [],
        candidacy_results=_extract_state_field(state, "candidacy_results") or [],
        approval_status=_extract_state_field(state, "approval_status"),
        excel_path=_extract_state_field(state, "excel_path"),
        errors=_extract_state_field(state, "errors") or [],
    )


def _build_automation_execution_detail(
    record: WorkflowRecord,
) -> AutomationExecutionDetail:
    """Build AutomationExecutionDetail from a WorkflowRecord."""
    state = record.state or {}
    return AutomationExecutionDetail(
        id=record.id,
        repository=record.repository,
        automation_profile=record.automation_profile,
        status=record.status,
        test_cases=_extract_state_field(state, "test_cases") or [],
        automation_candidates=_extract_state_field(state, "automation_candidates") or [],
        automation_plans=_extract_state_field(state, "automation_plans") or [],
        code_changes=_extract_state_field(state, "code_changes") or [],
        code_validation=_extract_state_field(state, "code_validation"),
        execution_result=_extract_state_field(state, "execution_result"),
        dom_snapshots=_extract_state_field(state, "dom_snapshots") or [],
        pull_request=_extract_state_field(state, "pull_request"),
        final_approval_status=_extract_state_field(state, "final_approval_status"),
        errors=_extract_state_field(state, "errors") or [],
    )


# ─── Phase 1: Test Generation ────────────────────────────────────────────────


@router.post(
    "/test-generation",
    response_model=TestGenerationDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_test_generation(
    request: CreateTestGenerationRequest,
    session: Session,
    principal: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
) -> TestGenerationDetail:
    """Create a Phase 1: Test Generation workflow.

    Produces structured test cases from an ADO work item, performs deduplication
    and automation candidacy scoring, then exports to Excel upon approval.
    """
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
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not resolve repository for the given ticket.",
        ) from exc

    _ensure_allowed_repository(resolved.repository, settings)
    profile = (
        request.automation_profile
        or resolved.automation_profile_hint
        or "python-pytest-playwright-voya"
    )

    # Create workflow record with phase marker in initial state.
    initial_state: dict[str, object] = {"workflow_type": "generation"}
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
        initial_state=initial_state,
    )
    return _build_test_generation_detail(record)


@router.get(
    "/{workflow_id}/test-generation",
    response_model=TestGenerationDetail,
)
async def get_test_generation(
    workflow_id: UUID, session: Session, _: Authenticated
) -> TestGenerationDetail:
    """Get Phase 1 test generation detail for a workflow."""
    record = await _required_workflow(session, workflow_id)
    return _build_test_generation_detail(record)


@router.get("/{workflow_id}/excel")
async def download_excel(
    workflow_id: UUID,
    session: Session,
    _: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    """Download the Phase 1 Excel artifact for a workflow.

    If the pre-generated file exists on disk, serves it directly.
    Otherwise, regenerates the Excel on-the-fly from the stored state.
    """
    record = await _required_workflow(session, workflow_id)
    state = record.state or {}

    # Try serving the pre-generated file first.
    excel_path = state.get("excel_path")
    if excel_path:
        path = Path(excel_path)
        if path.is_file():  # noqa: ASYNC240
            return FileResponse(
                path=path,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                filename=path.name,
            )

    # Fallback: regenerate from stored state.
    test_cases_raw = state.get("test_cases")
    if not test_cases_raw:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No test cases available to export.",
        )

    from backend.app.models.candidacy import AutomationCandidacyResult as CandResult
    from backend.app.models.deduplication import DeduplicationResult as DedupResult
    from backend.app.models.requirement import Requirement as ReqModel
    from backend.app.models.testcase import TestCase as TCModel
    from backend.app.models.testcase import TestScenario
    from backend.app.services.excel_export import ExcelExportService

    requirement_raw = state.get("requirement")
    requirement = ReqModel.model_validate(requirement_raw) if requirement_raw else ReqModel(
        id=record.ticket_id,
        ticket_id=record.ticket_id,
        summary="",
        description="",
        acceptance_criteria=[],
        functional_requirements=[],
        business_rules=[],
        ambiguities=[],
        unknowns=[],
    )

    test_cases = [TCModel.model_validate(tc) for tc in test_cases_raw]
    scenarios = [TestScenario.model_validate(s) for s in (state.get("scenarios") or [])]
    candidacy = [CandResult.model_validate(c) for c in (state.get("candidacy_results") or [])]
    dedup = [DedupResult.model_validate(d) for d in (state.get("dedup_results") or [])]

    export_service = ExcelExportService(settings.repository_workspace_root)
    output_path = export_service.export(
        workflow_id=str(workflow_id),
        ticket_id=record.ticket_id,
        ticket_title=requirement.summary or record.ticket_id,
        repository=record.repository,
        automation_profile=record.automation_profile,
        requirement=requirement,
        scenarios=scenarios,
        test_cases=test_cases,
        candidacy_results=candidacy,
        dedup_results=dedup,
    )

    return FileResponse(
        path=output_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=output_path.name,
    )


# ─── Phase 2: Automation Execution ───────────────────────────────────────────


@router.post(
    "/automation-execution",
    response_model=AutomationExecutionDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_automation_execution(
    session: Session,
    principal: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
    excel_file: Annotated[UploadFile, File(...)],
    repository: Annotated[str, Form(...)],
    automation_profile: Annotated[str, Form(...)],
    target_url: Annotated[str | None, Form()] = None,
) -> AutomationExecutionDetail:
    """Create a Phase 2: Automation Execution workflow.

    Accepts an uploaded Excel file (from Phase 1 or manual authoring), plus
    repository and automation profile, then runs the automation execution graph.
    """
    _ensure_allowed_repository(repository, settings)

    # Validate and save uploaded Excel file.
    if not excel_file.filename or not excel_file.filename.endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must be an .xlsx Excel workbook.",
        )

    # Store file in workspace directory.
    workspace_root = settings.repository_workspace_root
    upload_dir = workspace_root / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    import uuid as _uuid

    file_id = _uuid.uuid4().hex[:12]
    dest_path = upload_dir / f"{file_id}_{excel_file.filename}"
    content = await excel_file.read()
    dest_path.write_bytes(content)

    # Create workflow record with phase marker.
    initial_state: dict[str, object] = {
        "workflow_type": "automation",
        "excel_path": str(dest_path),
    }
    if target_url:
        initial_state["target_url"] = target_url

    # Automation execution may not have a ticket_id, use a synthetic one.
    ticket_id = f"automation-{file_id}"
    record = await WorkflowRepository(session).create(
        ticket_id,
        repository,
        automation_profile,
        principal.subject,
        initial_state=initial_state,
    )
    return _build_automation_execution_detail(record)


@router.get(
    "/{workflow_id}/automation-execution",
    response_model=AutomationExecutionDetail,
)
async def get_automation_execution(
    workflow_id: UUID, session: Session, _: Authenticated
) -> AutomationExecutionDetail:
    """Get Phase 2 automation execution detail for a workflow."""
    record = await _required_workflow(session, workflow_id)
    return _build_automation_execution_detail(record)
