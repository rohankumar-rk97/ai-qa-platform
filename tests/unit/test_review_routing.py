from backend.app.core.constants import WorkflowStatus
from backend.app.models.common import TestPriority, TestType
from backend.app.models.testcase import TestCase, TestStep
from backend.app.models.validation import TestCaseValidationResult
from backend.app.models.workflow import QAWorkflowState
from backend.app.workflows.qa import QAWorkflowNodes, WorkflowLimits


class _Unused:
    pass


def _nodes(attempts: int = 2) -> QAWorkflowNodes:
    # Agents/services are unused by the pure routing helpers under test.
    return QAWorkflowNodes(
        agents=_Unused(),  # type: ignore[arg-type]
        services=_Unused(),  # type: ignore[arg-type]
        limits=WorkflowLimits(test_generation_attempts=attempts, code_fix_attempts=attempts),
    )


def _state(
    *,
    attempt: int,
    passed: bool,
    with_cases: bool = True,
) -> QAWorkflowState:
    cases = []
    if with_cases:
        cases = [
            TestCase(
                id="TC1",
                scenario_id="S1",
                title="Case",
                requirement_ids=["R1"],
                priority=TestPriority.P1,
                test_type=TestType.FUNCTIONAL,
                steps=[TestStep(order=1, action="a", expected_result="b")],
                expected_result="b",
                automation_candidate=True,
            )
        ]
    return QAWorkflowState(
        workflow_id="wf-1",
        ticket_id="163207",
        repository="TTL-QA/tbo-api-automation",
        automation_profile="python-pytest-playwright",
        status=WorkflowStatus.RUNNING,
        test_cases=cases,
        test_validation=TestCaseValidationResult(
            passed=passed,
            coverage_score=0.8,
            quality_score=0.6,
            missing_scenarios=[],
            duplicate_tests=[],
            invalid_tests=[] if passed else ["tighten oracles"],
            recommendations=[],
        ),
        test_generation_attempt=attempt,
    )


def test_passed_review_goes_to_approval() -> None:
    assert _nodes().route_test_review(_state(attempt=1, passed=True)) == "test_approval"


def test_failed_review_retries_while_budget_remains() -> None:
    assert _nodes(attempts=2).route_test_review(_state(attempt=1, passed=False)) == (
        "generate_test_cases"
    )


def test_exhausted_review_escalates_to_human_when_cases_exist() -> None:
    assert _nodes(attempts=2).route_test_review(_state(attempt=2, passed=False)) == (
        "test_approval"
    )


def test_exhausted_review_blocks_only_when_no_cases() -> None:
    assert _nodes(attempts=2).route_test_review(
        _state(attempt=2, passed=False, with_cases=False)
    ) == "blocked"
