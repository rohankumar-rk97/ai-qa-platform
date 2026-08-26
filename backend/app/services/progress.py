"""Derive WorkflowProgress from QAWorkflowState for UI rendering.

This module maps the raw workflow state (which tracks *what* happened) into a
structured timeline (which tells the UI *how to display* it). The mapping is
stateless and pure: given a QAWorkflowState, it produces a WorkflowProgress.

No persistence is needed; progress is computed on-read from the checkpoint state.
"""

from __future__ import annotations

from backend.app.core.constants import WorkflowStatus
from backend.app.models.common import ApprovalDecision
from backend.app.models.progress import (
    StepKind,
    StepMetrics,
    StepStatus,
    WorkflowProgress,
    WorkflowStep,
)
from backend.app.models.workflow import QAWorkflowState


# Default limits (must match WorkflowLimits defaults in workflows/qa.py).
_DEFAULT_TEST_GEN_ATTEMPTS = 3
_DEFAULT_CODE_FIX_ATTEMPTS = 3


def build_progress(
    state: QAWorkflowState,
    *,
    test_generation_max: int = _DEFAULT_TEST_GEN_ATTEMPTS,
    code_fix_max: int = _DEFAULT_CODE_FIX_ATTEMPTS,
    current_node: str | None = None,
) -> WorkflowProgress:
    """Build a WorkflowProgress timeline from the current workflow state.

    Args:
        state: The persisted QAWorkflowState from the LangGraph checkpoint.
        test_generation_max: Maximum test generation attempts (from WorkflowLimits).
        code_fix_max: Maximum code fix attempts (from WorkflowLimits).
        current_node: The node currently being executed (from progress callback),
            used to mark the active step as "running".

    Returns:
        A WorkflowProgress instance ready for API serialization.
    """
    steps: list[WorkflowStep] = []

    # --- 1. Requirement Extraction ---
    steps.append(_requirement_extraction_step(state, current_node))

    # --- 2. Attachment & Design Extraction ---
    steps.append(_attachment_extraction_step(state, current_node))

    # --- 3. Requirement Review (HUMAN GATE) ---
    # In the current workflow this is implicit — after test case review approval
    # the requirement is considered accepted. We surface it as the first gate
    # since the user's flow diagram starts with it.
    # Note: The actual graph merges requirement review into the test_approval gate.
    # We map it based on whether scenarios were generated (meaning requirement was accepted).
    steps.append(_requirement_review_step(state, current_node))

    # --- 3. Scenario Generation ---
    steps.append(_scenario_generation_step(state, current_node))

    # --- 4. Test Case Generation ---
    steps.append(_test_case_generation_step(state, current_node, test_generation_max))

    # --- 5. Test Case Review (HUMAN GATE) ---
    steps.append(_test_case_review_step(state, current_node))

    # --- 6. Automation Planning ---
    steps.append(_automation_planning_step(state, current_node))

    # --- 7. Code Generation ---
    steps.append(_code_generation_step(state, current_node, code_fix_max))

    # --- 8. Code Validation (AUTOMATIC LOOP) ---
    steps.append(_code_validation_step(state, current_node))

    # --- 9. Test Execution (AUTOMATIC) ---
    steps.append(_test_execution_step(state, current_node))

    # --- 10. PR Creation ---
    steps.append(_pr_creation_step(state, current_node))

    # --- 11. PR Review (HUMAN GATE) ---
    steps.append(_pr_review_step(state, current_node))

    # Determine current step.
    active_step: str | None = None
    for step in steps:
        if step.status in (StepStatus.RUNNING, StepStatus.WAITING_APPROVAL):
            active_step = step.key
            break

    return WorkflowProgress(
        workflow_id=state.workflow_id,
        ticket_id=state.ticket_id,
        overall_status=state.status.value,
        steps=steps,
        current_step=active_step,
    )


# ---------------------------------------------------------------------------
# Step builders
# ---------------------------------------------------------------------------


def _requirement_extraction_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    if state.requirement is not None:
        criteria_count = len(state.requirement.acceptance_criteria)
        return WorkflowStep(
            key="requirement_extraction",
            label="Requirement Extraction",
            kind=StepKind.AGENT,
            status=StepStatus.COMPLETED,
            summary=f"Requirement extracted with {criteria_count} acceptance criteria",
            metrics=StepMetrics(count=criteria_count),
        )
    if current_node == "analyze_requirement":
        return WorkflowStep(
            key="requirement_extraction",
            label="Requirement Extraction",
            kind=StepKind.AGENT,
            status=StepStatus.RUNNING,
        )
    if state.work_item is not None:
        # Ticket fetched but requirement not yet analyzed.
        return WorkflowStep(
            key="requirement_extraction",
            label="Requirement Extraction",
            kind=StepKind.AGENT,
            status=StepStatus.PENDING,
        )
    return WorkflowStep(
        key="requirement_extraction",
        label="Requirement Extraction",
        kind=StepKind.AGENT,
        status=StepStatus.PENDING,
    )


def _attachment_extraction_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    """Step for attachment download and Figma design context extraction."""
    if state.attachment_context is not None:
        figma_count = len(state.attachment_context.figma_designs)
        doc_count = len(state.attachment_context.parsed_documents)
        parts: list[str] = []
        if figma_count > 0:
            parts.append(f"{figma_count} Figma design{'s' if figma_count != 1 else ''}")
        if doc_count > 0:
            parts.append(f"{doc_count} document{'s' if doc_count != 1 else ''}")
        if not parts:
            summary = "No attachments or designs found"
        else:
            summary = f"Extracted {', '.join(parts)}"
        return WorkflowStep(
            key="extract_attachments",
            label="Attachment & Design Extraction",
            kind=StepKind.AGENT,
            status=StepStatus.COMPLETED,
            summary=summary,
            metrics=StepMetrics(count=figma_count + doc_count),
        )
    if current_node == "extract_attachments":
        return WorkflowStep(
            key="extract_attachments",
            label="Attachment & Design Extraction",
            kind=StepKind.AGENT,
            status=StepStatus.RUNNING,
        )
    # If ticket is fetched but attachments not yet extracted — pending.
    if state.work_item is not None:
        return WorkflowStep(
            key="extract_attachments",
            label="Attachment & Design Extraction",
            kind=StepKind.AGENT,
            status=StepStatus.PENDING,
        )
    return WorkflowStep(
        key="extract_attachments",
        label="Attachment & Design Extraction",
        kind=StepKind.AGENT,
        status=StepStatus.PENDING,
    )


def _requirement_review_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    """Maps to the first part of the test_approval gate.

    In the current graph topology, the requirement is implicitly approved when the
    human approves test cases (since test cases are derived from the requirement).
    We represent this as a separate visible step for the QA engineer.
    """
    if state.requirement is None:
        return WorkflowStep(
            key="requirement_review",
            label="Requirement Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.PENDING,
        )
    # If scenarios exist, the requirement was implicitly accepted and the workflow
    # moved forward.
    if state.scenarios:
        return WorkflowStep(
            key="requirement_review",
            label="Requirement Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.APPROVED,
            summary="Requirement accepted",
        )
    # Requirement exists but no scenarios yet — currently running scenario gen
    # which means requirement was implicitly accepted to proceed.
    if current_node in ("generate_scenarios", "test_approval"):
        return WorkflowStep(
            key="requirement_review",
            label="Requirement Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.APPROVED,
            summary="Requirement accepted",
        )
    return WorkflowStep(
        key="requirement_review",
        label="Requirement Review",
        kind=StepKind.HUMAN_GATE,
        status=StepStatus.PENDING,
    )


def _scenario_generation_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    if state.scenarios:
        return WorkflowStep(
            key="scenario_generation",
            label="Scenario Generation",
            kind=StepKind.AGENT,
            status=StepStatus.COMPLETED,
            summary=f"{len(state.scenarios)} scenarios generated",
            metrics=StepMetrics(count=len(state.scenarios)),
        )
    if current_node == "generate_scenarios":
        return WorkflowStep(
            key="scenario_generation",
            label="Scenario Generation",
            kind=StepKind.AGENT,
            status=StepStatus.RUNNING,
        )
    return WorkflowStep(
        key="scenario_generation",
        label="Scenario Generation",
        kind=StepKind.AGENT,
        status=StepStatus.PENDING,
    )


def _test_case_generation_step(
    state: QAWorkflowState, current_node: str | None, max_attempts: int
) -> WorkflowStep:
    if state.test_cases:
        automation_count = sum(1 for tc in state.test_cases if tc.automation_candidate)
        summary = (
            f"{len(state.test_cases)} test cases generated"
            f" ({automation_count} automation candidates)"
        )
        metrics = StepMetrics(
            count=len(state.test_cases),
            attempt=state.test_generation_attempt or 1,
            max_attempts=max_attempts,
        )
        return WorkflowStep(
            key="test_case_generation",
            label="Test Case Generation",
            kind=StepKind.AGENT,
            status=StepStatus.COMPLETED,
            summary=summary,
            metrics=metrics,
        )
    if current_node == "generate_test_cases":
        return WorkflowStep(
            key="test_case_generation",
            label="Test Case Generation",
            kind=StepKind.AGENT,
            status=StepStatus.RUNNING,
            metrics=StepMetrics(
                attempt=state.test_generation_attempt + 1,
                max_attempts=max_attempts,
            ),
        )
    return WorkflowStep(
        key="test_case_generation",
        label="Test Case Generation",
        kind=StepKind.AGENT,
        status=StepStatus.PENDING,
    )


def _test_case_review_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    """Human gate for test case approval."""
    # Approved: automation plans exist (means we passed the gate).
    if state.approval_status is ApprovalDecision.APPROVE or state.automation_plans:
        passed_count = len(state.test_cases)
        return WorkflowStep(
            key="test_case_review",
            label="Test Case Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.APPROVED,
            summary=f"{passed_count} test cases approved",
            metrics=StepMetrics(count=passed_count),
        )
    if state.approval_status is ApprovalDecision.REJECT:
        return WorkflowStep(
            key="test_case_review",
            label="Test Case Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.REJECTED,
            summary="Test cases rejected",
        )
    if state.approval_status is ApprovalDecision.REQUEST_CHANGES:
        return WorkflowStep(
            key="test_case_review",
            label="Test Case Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.CHANGES_REQUESTED,
            summary=state.approval_feedback or "Changes requested",
        )
    # Waiting for approval.
    if current_node == "test_approval" or (
        state.test_cases
        and state.test_validation is not None
        and state.approval_status is None
        and not state.automation_plans
    ):
        return WorkflowStep(
            key="test_case_review",
            label="Test Case Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.WAITING_APPROVAL,
            summary=f"{len(state.test_cases)} test cases awaiting review",
        )
    return WorkflowStep(
        key="test_case_review",
        label="Test Case Review",
        kind=StepKind.HUMAN_GATE,
        status=StepStatus.PENDING,
    )


def _automation_planning_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    if state.automation_plans:
        return WorkflowStep(
            key="automation_planning",
            label="Automation Planning",
            kind=StepKind.AGENT,
            status=StepStatus.COMPLETED,
            summary=f"{len(state.automation_plans)} automation plans created",
            metrics=StepMetrics(count=len(state.automation_plans)),
        )
    if current_node == "automation_planning":
        return WorkflowStep(
            key="automation_planning",
            label="Automation Planning",
            kind=StepKind.AGENT,
            status=StepStatus.RUNNING,
        )
    return WorkflowStep(
        key="automation_planning",
        label="Automation Planning",
        kind=StepKind.AGENT,
        status=StepStatus.PENDING,
    )


def _code_generation_step(
    state: QAWorkflowState, current_node: str | None, max_attempts: int
) -> WorkflowStep:
    if state.code_changes:
        files_changed = len(state.code_changes)
        lines_added = sum(c.lines_added for c in state.code_changes)
        summary = f"{files_changed} files changed (+{lines_added} lines)"
        if state.code_fix_attempt > 1:
            summary += f" (attempt {state.code_fix_attempt}/{max_attempts})"
        return WorkflowStep(
            key="code_generation",
            label="Code Generation",
            kind=StepKind.AGENT,
            status=StepStatus.COMPLETED,
            summary=summary,
            metrics=StepMetrics(
                count=files_changed,
                attempt=state.code_fix_attempt,
                max_attempts=max_attempts,
            ),
        )
    if current_node in ("generate_automation", "repository_analysis"):
        return WorkflowStep(
            key="code_generation",
            label="Code Generation",
            kind=StepKind.AGENT,
            status=StepStatus.RUNNING,
            metrics=StepMetrics(
                attempt=state.code_fix_attempt + 1,
                max_attempts=max_attempts,
            ),
        )
    return WorkflowStep(
        key="code_generation",
        label="Code Generation",
        kind=StepKind.AGENT,
        status=StepStatus.PENDING,
    )


def _code_validation_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    if state.code_validation is not None:
        cv = state.code_validation
        if cv.passed:
            parts: list[str] = []
            if cv.compile_passed:
                parts.append("compile")
            if cv.lint_passed:
                parts.append("lint")
            if cv.tests_passed:
                parts.append("tests")
            summary = f"Validation passed ({', '.join(parts)})"
            return WorkflowStep(
                key="code_validation",
                label="Code Validation",
                kind=StepKind.VALIDATION,
                status=StepStatus.COMPLETED,
                summary=summary,
                metrics=StepMetrics(
                    passed=int(cv.compile_passed) + int(cv.lint_passed) + int(cv.tests_passed),
                    failed=3 - (int(cv.compile_passed) + int(cv.lint_passed) + int(cv.tests_passed)),
                    attempt=cv.attempt,
                ),
            )
        else:
            error_count = len(cv.errors)
            summary = f"Validation failed: {error_count} error(s)"
            # If we're looping back, mark as running instead of failed.
            status = StepStatus.FAILED
            if current_node == "generate_automation":
                status = StepStatus.RUNNING
            return WorkflowStep(
                key="code_validation",
                label="Code Validation",
                kind=StepKind.VALIDATION,
                status=status,
                summary=summary,
                metrics=StepMetrics(
                    failed=error_count,
                    attempt=cv.attempt,
                ),
            )
    if current_node == "validate_automation":
        return WorkflowStep(
            key="code_validation",
            label="Code Validation",
            kind=StepKind.VALIDATION,
            status=StepStatus.RUNNING,
        )
    return WorkflowStep(
        key="code_validation",
        label="Code Validation",
        kind=StepKind.VALIDATION,
        status=StepStatus.PENDING,
    )


def _test_execution_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    if state.execution_result is not None:
        er = state.execution_result
        total = er.test_results.get("total", 0) or (
            er.test_results.get("passed", 0) + len(er.failed_tests)
        )
        passed = er.test_results.get("passed", total - len(er.failed_tests))
        failed = len(er.failed_tests)
        timed_out_suffix = " (timed out)" if er.timed_out else ""

        if state.execution_validated:
            summary = f"{total} tests executed, {passed} passed{timed_out_suffix}"
            status = StepStatus.COMPLETED
        else:
            summary = f"{total} tests executed, {failed} failed{timed_out_suffix}"
            status = StepStatus.FAILED

        return WorkflowStep(
            key="test_execution",
            label="Test Execution",
            kind=StepKind.EXECUTION,
            status=status,
            summary=summary,
            metrics=StepMetrics(
                count=total,
                passed=passed,
                failed=failed,
                duration_seconds=er.duration_seconds,
            ),
        )
    if current_node in ("execute_tests", "analyze_execution"):
        return WorkflowStep(
            key="test_execution",
            label="Test Execution",
            kind=StepKind.EXECUTION,
            status=StepStatus.RUNNING,
        )
    return WorkflowStep(
        key="test_execution",
        label="Test Execution",
        kind=StepKind.EXECUTION,
        status=StepStatus.PENDING,
    )


def _pr_creation_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    if state.pull_request is not None:
        return WorkflowStep(
            key="pr_creation",
            label="PR Creation",
            kind=StepKind.GIT,
            status=StepStatus.COMPLETED,
            summary=f"PR #{state.pull_request.id} created",
        )
    if state.git_result is not None and current_node in (
        "create_git_branch",
        "apply_changes",
        "commit_changes",
        "push_branch",
        "create_pull_request",
    ):
        return WorkflowStep(
            key="pr_creation",
            label="PR Creation",
            kind=StepKind.GIT,
            status=StepStatus.RUNNING,
            summary=f"Branch: {state.git_result.branch}",
        )
    return WorkflowStep(
        key="pr_creation",
        label="PR Creation",
        kind=StepKind.GIT,
        status=StepStatus.PENDING,
    )


def _pr_review_step(
    state: QAWorkflowState, current_node: str | None
) -> WorkflowStep:
    """Final human gate before merge."""
    if state.final_approval_status is ApprovalDecision.APPROVE:
        return WorkflowStep(
            key="pr_review",
            label="PR Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.APPROVED,
            summary="PR approved for merge",
        )
    if state.final_approval_status is ApprovalDecision.REJECT:
        return WorkflowStep(
            key="pr_review",
            label="PR Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.REJECTED,
            summary="PR rejected",
        )
    if state.final_approval_status is ApprovalDecision.REQUEST_CHANGES:
        return WorkflowStep(
            key="pr_review",
            label="PR Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.CHANGES_REQUESTED,
            summary=state.final_approval_feedback or "Changes requested on PR",
        )
    # Waiting for review.
    if current_node == "final_approval" or (
        state.git_result is not None
        and state.execution_validated
        and state.final_approval_status is None
        and state.pull_request is None
    ):
        return WorkflowStep(
            key="pr_review",
            label="PR Review",
            kind=StepKind.HUMAN_GATE,
            status=StepStatus.WAITING_APPROVAL,
            summary="Awaiting PR review",
        )
    return WorkflowStep(
        key="pr_review",
        label="PR Review",
        kind=StepKind.HUMAN_GATE,
        status=StepStatus.PENDING,
    )
