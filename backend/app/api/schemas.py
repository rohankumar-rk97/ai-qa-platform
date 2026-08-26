from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.models.automation import AutomationPlan, CodeChange, PullRequest
from backend.app.models.common import ApprovalDecision
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.testcase import TestCase
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
    TestCaseValidationResult,
)


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class WorkflowCreate(ApiModel):
    ticket_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    # Optional: when omitted, resolved from git commit/PR linked on the Azure work item.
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


class WorkflowResponse(ApiModel):
    id: UUID
    ticket_id: str
    repository: str
    automation_profile: str
    status: str
    state: dict[str, Any]
    created_by: str
    created_at: datetime
    updated_at: datetime
    version: int


class WorkflowSummary(ApiModel):
    id: UUID
    ticket_id: str
    repository: str
    automation_profile: str
    status: str
    workflow_type: str | None = None
    test_case_count: int = 0
    has_automation: bool = False
    pull_request_url: str | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowStatusResponse(ApiModel):
    id: UUID
    status: str
    node: str | None = None
    message: str | None = None
    updated_at: datetime


class WorkflowDetail(ApiModel):
    id: UUID
    ticket_id: str
    repository: str
    automation_profile: str
    status: str
    requirement: Requirement | None = None
    requirement_validation: RequirementValidationResult | None = None
    test_cases: list[TestCase] = Field(default_factory=list)
    test_validation: TestCaseValidationResult | None = None
    approval_status: ApprovalDecision | None = None
    approval_feedback: str | None = None
    automation_plans: list[AutomationPlan] = Field(default_factory=list)
    code_changes: list[CodeChange] = Field(default_factory=list)
    code_validation: CodeValidationResult | None = None
    execution_result: ExecutionResult | None = None
    pull_request: PullRequest | None = None
    errors: list[dict[str, Any]] = Field(default_factory=list)


class AutomationResponse(ApiModel):
    workflow_id: UUID
    plans: list[AutomationPlan] = Field(default_factory=list)
    code_changes: list[CodeChange] = Field(default_factory=list)
    code_validation: CodeValidationResult | None = None
    execution_result: ExecutionResult | None = None


class DiffResponse(ApiModel):
    workflow_id: UUID
    branch: str | None = None
    unified_diff: str = ""
    files_changed: list[str] = Field(default_factory=list)
    lines_added: int = 0
    lines_removed: int = 0


class ApprovalCreate(ApiModel):
    gate: str = Field(
        default="test_cases", min_length=1, max_length=64, pattern=r"^[a-z0-9._-]+$"
    )
    decision: ApprovalDecision
    feedback: str | None = Field(default=None, max_length=4000)


class WorkflowCancelRequest(ApiModel):
    reason: str | None = Field(default=None, max_length=1000)


class ApprovalResponse(ApiModel):
    id: UUID
    workflow_id: UUID
    gate: str
    decision: str
    feedback: str | None
    actor_id: str
    created_at: datetime


class ArtifactResponse(ApiModel):
    id: UUID
    workflow_id: UUID
    artifact_type: str
    content: dict[str, Any]
    created_at: datetime


class EventResponse(ApiModel):
    id: UUID
    workflow_id: UUID
    event_type: str
    payload: dict[str, Any]
    actor_id: str | None
    created_at: datetime


class JobCreate(ApiModel):
    job_type: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9._-]+$")
    workflow_id: UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class JobResponse(ApiModel):
    id: UUID
    workflow_id: UUID | None
    job_type: str
    status: str
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    attempts: int
    max_attempts: int
    available_at: datetime
    lease_owner: str | None
    lease_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


class LogEntry(ApiModel):
    id: UUID
    workflow_id: UUID
    ticket_id: str
    event_type: str
    node: str | None = None
    status: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    duration_ms: float | None = None
    agent: str | None = None
    model: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    actor_id: str | None = None
    created_at: datetime


class LogListResponse(ApiModel):
    items: list[LogEntry]
    total: int
    page: int
    page_size: int


class DebugEventEntry(BaseModel):
    """A single event in the debug timeline with enriched context."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    event_type: str
    node: str | None = None
    status: str | None = None
    duration_ms: float | None = None
    agent: str | None = None
    model: str | None = None
    token_usage: dict[str, int] | None = None
    error: dict[str, str] | None = None
    created_at: datetime


class DebugArtifactSummary(BaseModel):
    """Condensed artifact data relevant for debugging."""

    model_config = ConfigDict(extra="forbid")

    artifact_type: str
    created_at: datetime
    content: dict[str, Any]


class DebugWorkflowError(BaseModel):
    """A structured error from the workflow state."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    node: str | None = None
    severity: str = "error"
    retryable: bool = False
    occurred_at: datetime | None = None


class DebugStateContext(BaseModel):
    """Key workflow state fields useful for diagnosing failures."""

    model_config = ConfigDict(extra="forbid")

    current_node: str | None = None
    status: str | None = None
    pending_gate: str | None = None
    code_fix_attempt: int | None = None
    last_error: str | None = None
    approval_status: str | None = None


class WorkflowDebugBundle(ApiModel):
    """Rich debugging view combining events, artifacts, errors, and state."""

    workflow_id: UUID
    ticket_id: str
    repository: str
    automation_profile: str
    status: str
    created_at: datetime
    updated_at: datetime

    # Full event timeline with token usage and error details
    events: list[DebugEventEntry] = Field(default_factory=list)

    # Key artifacts for debugging (execution results, validation, errors)
    execution_result: DebugArtifactSummary | None = None
    code_validation: DebugArtifactSummary | None = None
    errors_artifact: DebugArtifactSummary | None = None

    # Structured errors from workflow state
    workflow_errors: list[DebugWorkflowError] = Field(default_factory=list)

    # State snapshot for context
    state_context: DebugStateContext = Field(default_factory=DebugStateContext)

    # Summary stats
    total_events: int = 0
    total_duration_ms: float = 0
    total_tokens: int = 0
    error_count: int = 0
    llm_call_count: int = 0


class PromptCreate(ApiModel):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9._-]+$")
    template: str = Field(min_length=1, max_length=100_000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PromptResponse(ApiModel):
    id: UUID
    name: str
    version: int
    template: str
    metadata: dict[str, Any] = Field(validation_alias="metadata_")
    active: bool
    created_by: str
    created_at: datetime
