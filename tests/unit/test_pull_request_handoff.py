import pytest
from backend.app.core.config import Settings
from backend.app.models.automation import (
    AutomationPlan,
    ChangeType,
    CodeChange,
    PullRequestContext,
)
from backend.app.models.common import TestPriority as Priority
from backend.app.models.common import TestType as CaseType
from backend.app.models.requirement import AcceptanceCriterion, Requirement
from backend.app.models.testcase import TestCase as Case
from backend.app.models.testcase import TestStep as Step
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
)
from backend.app.models.validation import TestCaseValidationResult as CaseValidationResult
from backend.app.services.live import build_pull_request_description
from pydantic import ValidationError


def _context() -> PullRequestContext:
    return PullRequestContext(
        workflow_id="workflow-123",
        ticket_id="ADO-42",
        requirement=Requirement(
            id="requirement-1",
            ticket_id="ADO-42",
            summary="Notify owner@example.com ## injected",
            description="Description is intentionally not published",
            acceptance_criteria=[
                AcceptanceCriterion(id="AC-1", text="password=hunter2 sends notification")
            ],
            ambiguities=["Delivery timing is not specified"],
        ),
        test_cases=[
            Case(
                id="TC-1",
                scenario_id="scenario-1",
                title="Send the expected notification",
                requirement_ids=["requirement-1"],
                priority=Priority.P1,
                test_type=CaseType.FUNCTIONAL,
                steps=[Step(order=1, action="Run", expected_result="Pass")],
                expected_result="Notification sent",
                automation_candidate=True,
                risk="Provider availability is assumed",
            )
        ],
        test_validation=CaseValidationResult(
            passed=True,
            coverage_score=0.95,
            quality_score=0.9,
        ),
        automation_plans=[
            AutomationPlan(
                test_case_id="TC-1",
                framework="pytest",
                implementation_steps=["Add test"],
            )
        ],
        code_changes=[
            CodeChange(
                path="tests/test_notifications.py",
                change_type=ChangeType.CREATE,
                unified_diff="+ SECRET-DIFF",
                lines_added=12,
                rationale="Automate TC-1",
            )
        ],
        code_validation=CodeValidationResult(
            passed=True,
            compile_passed=True,
            lint_passed=True,
            tests_passed=True,
            attempt=1,
        ),
        execution_result=ExecutionResult(
            command_type="unit_test",
            exit_code=0,
            stdout="SECRET-STDOUT",
            stderr="SECRET-STDERR",
            test_results={"passed": 7},
            duration_seconds=1.25,
        ),
    )


def test_pull_request_description_has_bounded_sanitized_handoff_sections() -> None:
    description = build_pull_request_description(_context())

    assert [line for line in description.splitlines() if line.startswith("## ")] == [
        "## Requirement",
        "## Test Cases",
        "## Automation Changes",
        "## Validation",
        "## Execution",
        "## Risks / Assumptions",
    ]
    assert "workflow\\-123" in description
    assert "ADO\\-42" in description
    assert "95.00%" in description
    assert "tests/test\\_notifications\\.py" in description
    assert "redacted\\-email" in description
    assert "owner@example.com" not in description
    assert "hunter2" not in description
    assert "SECRET-DIFF" not in description
    assert "SECRET-STDOUT" not in description
    assert "SECRET-STDERR" not in description
    assert len(description) < 20_000


def test_target_branch_requires_explicit_allowlist() -> None:
    with pytest.raises(ValidationError, match="AZURE_REPOS_TARGET_BRANCH"):
        Settings(app_env="test", azure_repos_target_branch="release")

    settings = Settings(
        app_env="test",
        azure_repos_target_branch="release",
        azure_repos_allowed_target_branches=["release"],
    )
    assert settings.azure_repos_target_branch == "release"
