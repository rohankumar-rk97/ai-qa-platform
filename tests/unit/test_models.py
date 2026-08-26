"""Domain model contract tests (owned by quality/frontend scaffolding agent)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from backend.app.core.constants import WorkflowStatus
from backend.app.models.automation import ChangeType, CodeChange
from backend.app.models.common import ApprovalDecision
from backend.app.models.common import TestPriority as Priority
from backend.app.models.common import TestType as CaseType
from backend.app.models.requirement import AcceptanceCriterion, Requirement
from backend.app.models.testcase import TestCase as CaseModel
from backend.app.models.testcase import TestStep as StepModel
from backend.app.models.validation import TestCaseValidationResult as ValidationResult
from backend.app.models.workflow import Approval, QAWorkflowState
from pydantic import ValidationError


def test_requirement_round_trip() -> None:
    req = Requirement(
        id="REQ-1",
        ticket_id="123",
        summary="Coupon validation",
        description="Apply coupon at checkout",
        acceptance_criteria=[
            AcceptanceCriterion(id="ac1", text="Valid coupon reduces total"),
        ],
        unknowns=["Discount stacking rules unknown"],
    )
    payload = req.model_dump()
    restored = Requirement.model_validate(payload)
    assert restored.ticket_id == "123"
    assert restored.unknowns == ["Discount stacking rules unknown"]


def test_test_case_requires_unique_step_order() -> None:
    with pytest.raises(ValidationError):
        CaseModel(
            id="TC-1",
            scenario_id="SC-1",
            title="Duplicate steps",
            requirement_ids=["REQ-1"],
            priority=Priority.P0,
            test_type=CaseType.FUNCTIONAL,
            steps=[
                StepModel(order=1, action="Open", expected_result="Page"),
                StepModel(order=1, action="Again", expected_result="Fail"),
            ],
            expected_result="ok",
            automation_candidate=True,
        )


def test_code_change_rejects_path_traversal() -> None:
    with pytest.raises(ValidationError):
        CodeChange(
            path="../secrets.txt",
            change_type=ChangeType.CREATE,
            unified_diff="+x",
            rationale="bad",
        )


def test_workflow_state_defaults() -> None:
    state = QAWorkflowState(
        workflow_id="wf-1",
        ticket_id="42",
        repository="org/project/_git/repo",
        automation_profile="python-pytest-playwright",
    )
    assert state.status == WorkflowStatus.QUEUED
    assert state.test_cases == []
    assert state.errors == []


def test_approval_model() -> None:
    approval = Approval(
        id=uuid4(),
        workflow_id=uuid4(),
        gate="pre_automation",
        decision=ApprovalDecision.APPROVE,
        actor_id="local-developer",
        created_at=datetime.now(UTC),
    )
    assert approval.feedback is None


def test_validation_scores_bounds() -> None:
    result = ValidationResult(
        passed=True,
        coverage_score=0.9,
        quality_score=0.85,
    )
    assert result.passed is True
    with pytest.raises(ValidationError):
        ValidationResult(passed=False, coverage_score=1.5, quality_score=0.1)
