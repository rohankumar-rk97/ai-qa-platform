"""Phase 2: Automation Execution workflow state model.

This state drives the automation_execution LangGraph workflow which consumes
an Excel artifact (from Phase 1 or manual authoring), filters automation
candidates, inspects DOM via Playwright MCP, generates test code, validates,
executes, and creates a pull request.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from backend.app.core.constants import WorkflowStatus
from backend.app.models.automation import (
    AutomationPlan,
    CodeChange,
    GitChange,
    PullRequest,
)
from backend.app.models.common import (
    ApprovalDecision,
    StrictModel,
    WorkflowError,
)
from backend.app.models.dom import DOMSnapshot
from backend.app.models.testcase import TestCase
from backend.app.models.validation import CodeValidationResult, ExecutionResult


class AutomationExecutionState(StrictModel):
    """Workflow state for Phase 2: Automation Execution.

    Nodes:
      parse_excel → filter_candidates → plan_automation
      → analyze_repository → inspect_dom → generate_automation
      → validate_automation → execute_tests → analyze_execution
      → create_git_branch → commit_changes → push_branch
      → final_approval → create_pull_request → update_registry
    """

    workflow_id: str
    repository: str
    automation_profile: str
    excel_path: str  # Input: path to the consumed .xlsx
    target_url: str | None = None  # For Playwright MCP DOM inspection
    status: WorkflowStatus = WorkflowStatus.QUEUED

    # Parsed from Excel
    test_cases: list[TestCase] = Field(default_factory=list)
    automation_candidates: list[TestCase] = Field(default_factory=list)

    # Automation artifacts
    automation_plans: list[AutomationPlan] = Field(default_factory=list)
    repository_context: str | None = None
    dom_snapshots: list[DOMSnapshot] = Field(default_factory=list)
    code_changes: list[CodeChange] = Field(default_factory=list)
    code_validation: CodeValidationResult | None = None

    # Execution
    execution_result: ExecutionResult | None = None
    execution_validated: bool | None = None

    # Git
    git_result: GitChange | None = None

    # Approval
    final_approval_status: ApprovalDecision | None = None
    final_approval_feedback: str | None = None
    pull_request: PullRequest | None = None

    # Loop control
    code_fix_attempt: int = Field(default=0, ge=0)

    # Errors
    errors: Annotated[list[WorkflowError], Field(default_factory=list)]
