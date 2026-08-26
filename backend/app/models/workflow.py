from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field

from backend.app.core.constants import WorkflowStatus
from backend.app.models.attachment import AttachmentContext
from backend.app.models.automation import (
    AutomationPlan,
    CodeChange,
    GitChange,
    PullRequest,
)
from backend.app.models.common import (
    ApprovalDecision,
    KnowledgeItem,
    StrictModel,
    WorkflowError,
)
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.testcase import TestCase, TestScenario
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
    TestCaseValidationResult,
)
from backend.app.tools.azure_devops import WorkItem
from backend.app.tools.execution import ExecutionRequest


class Approval(StrictModel):
    id: UUID
    workflow_id: UUID
    gate: str
    decision: ApprovalDecision
    feedback: str | None = None
    actor_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class QAWorkflowState(StrictModel):
    workflow_id: str
    ticket_id: str
    repository: str
    automation_profile: str
    status: WorkflowStatus = WorkflowStatus.QUEUED
    work_item: WorkItem | None = None
    requirement: Requirement | None = None
    attachment_context: AttachmentContext | None = None
    retrieved_context: list[KnowledgeItem] = Field(default_factory=list)
    scenarios: list[TestScenario] = Field(default_factory=list)
    test_cases: list[TestCase] = Field(default_factory=list)
    test_validation: TestCaseValidationResult | None = None
    approval_status: ApprovalDecision | None = None
    approval_feedback: str | None = None
    gap_approval_status: ApprovalDecision | None = None
    automation_plans: list[AutomationPlan] = Field(default_factory=list)
    repository_context: str | None = None
    code_changes: list[CodeChange] = Field(default_factory=list)
    code_validation: CodeValidationResult | None = None
    execution_request: ExecutionRequest | None = None
    execution_result: ExecutionResult | None = None
    execution_validated: bool | None = None
    git_result: GitChange | None = None
    final_approval_status: ApprovalDecision | None = None
    final_approval_feedback: str | None = None
    pull_request: PullRequest | None = None
    test_generation_attempt: int = Field(default=0, ge=0)
    code_fix_attempt: int = Field(default=0, ge=0)
    requirement_validation: RequirementValidationResult | None = None
    errors: Annotated[list[WorkflowError], Field(default_factory=list)]
