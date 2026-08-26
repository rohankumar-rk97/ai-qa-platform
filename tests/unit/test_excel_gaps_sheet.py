"""Unit tests for the Requirement Gaps sheet in Excel export."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from openpyxl import load_workbook

from backend.app.models.candidacy import (
    AutomationCandidacyResult,
    AutomationRecommendation,
    AutomationSurface,
)
from backend.app.models.common import Severity
from backend.app.models.deduplication import DeduplicationResult, DedupStatus
from backend.app.models.requirement import AcceptanceCriterion, Requirement
from backend.app.models.requirement_validation import (
    AcceptanceCriteriaGap,
    CodeChangeDiscrepancy,
    CriteriaStatus,
    DiscrepancyKind,
    RequirementValidationResult,
)
from backend.app.models.testcase import TestCase, TestScenario, TestStep
from backend.app.services.excel_export import ExcelExportService


# ──────────────────────────────────────────────────────────────────────────────
# Fixtures
# ──────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def output_dir() -> Path:
    with TemporaryDirectory() as tmp:
        yield Path(tmp)


@pytest.fixture
def export_service(output_dir: Path) -> ExcelExportService:
    return ExcelExportService(output_dir)


@pytest.fixture
def requirement() -> Requirement:
    return Requirement(
        id="R1",
        ticket_id="12345",
        summary="Login feature",
        description="Implement login page",
        acceptance_criteria=[
            AcceptanceCriterion(id="AC1", text="User can login with valid credentials"),
            AcceptanceCriterion(id="AC2", text="Error shown for invalid credentials"),
        ],
    )


@pytest.fixture
def test_cases() -> list[TestCase]:
    return [
        TestCase(
            id="TC1",
            title="Valid login test",
            scenario_id="S1",
            requirement_ids=["R1"],
            priority="P1",
            test_type="functional",
            steps=[TestStep(order=1, action="Enter valid creds", expected_result="Login succeeds")],
            expected_result="User logged in",
            automation_candidate=True,
        )
    ]


@pytest.fixture
def scenarios() -> list[TestScenario]:
    return [
        TestScenario(
            id="S1",
            title="Happy path login",
            description="Test valid login",
            test_type="functional",
            requirement_ids=["R1"],
            rationale="Verify basic login functionality",
        )
    ]


@pytest.fixture
def candidacy_results() -> list[AutomationCandidacyResult]:
    return [
        AutomationCandidacyResult(
            test_case_id="TC1",
            automation_score=85,
            candidate=True,
            surface=AutomationSurface.UI,
            recommendation=AutomationRecommendation.AUTOMATE_UI,
            reasoning="Straightforward UI flow",
            confidence=0.9,
        )
    ]


@pytest.fixture
def dedup_results() -> list[DeduplicationResult]:
    return [
        DeduplicationResult(
            test_case_id="TC1",
            dedup_status=DedupStatus.NEW,
            confidence=0.95,
            reasoning="No existing test matches",
            recommendation="Add as new test",
        )
    ]


@pytest.fixture
def validation_result() -> RequirementValidationResult:
    return RequirementValidationResult(
        aligned=False,
        summary="Code partially implements the login feature; error handling is missing.",
        discrepancies=[
            CodeChangeDiscrepancy(
                kind=DiscrepancyKind.MISSING_IMPLEMENTATION,
                severity=Severity.ERROR,
                file_path="src/login/handler.ts",
                description="No error message shown for invalid credentials",
                related_requirement="AC2",
            ),
            CodeChangeDiscrepancy(
                kind=DiscrepancyKind.EXTRA_CHANGE,
                severity=Severity.WARNING,
                file_path="src/utils/logger.ts",
                description="Logging utility added but not mentioned in requirements",
            ),
        ],
        criteria_assessment=[
            AcceptanceCriteriaGap(
                criterion="User can login with valid credentials",
                status=CriteriaStatus.FULLY_MET,
                evidence="src/login/handler.ts implements authentication flow",
            ),
            AcceptanceCriteriaGap(
                criterion="Error shown for invalid credentials",
                status=CriteriaStatus.NOT_MET,
                gap_description="No error display logic found in the diff",
            ),
        ],
        extra_changes_summary="Logger utility added outside of stated requirements",
        coverage_ratio=0.5,
        recommendations=[
            "Implement error display for invalid credentials",
            "Verify logger addition is intentional",
        ],
    )


# ──────────────────────────────────────────────────────────────────────────────
# Tests
# ──────────────────────────────────────────────────────────────────────────────


def test_export_with_validation_produces_gaps_sheet(
    export_service: ExcelExportService,
    requirement: Requirement,
    scenarios: list[TestScenario],
    test_cases: list[TestCase],
    candidacy_results: list[AutomationCandidacyResult],
    dedup_results: list[DeduplicationResult],
    validation_result: RequirementValidationResult,
) -> None:
    path = export_service.export(
        workflow_id="wf-123",
        ticket_id="12345",
        ticket_title="Login Feature",
        repository="TTL-QA/voya-playwright-automation",
        automation_profile="python-pytest-playwright-voya",
        requirement=requirement,
        scenarios=scenarios,
        test_cases=test_cases,
        candidacy_results=candidacy_results,
        dedup_results=dedup_results,
        requirement_validation=validation_result,
    )

    wb = load_workbook(str(path))
    sheet_names = wb.sheetnames

    # "Requirement Gaps" should exist
    assert "Requirement Gaps" in sheet_names

    # Should be after Requirements and before Scenarios
    req_idx = sheet_names.index("Requirements")
    gaps_idx = sheet_names.index("Requirement Gaps")
    scenarios_idx = sheet_names.index("Scenarios")
    assert req_idx < gaps_idx < scenarios_idx

    ws = wb["Requirement Gaps"]
    # Read all values
    all_values = []
    for row in ws.iter_rows(values_only=True):
        all_values.append(list(row))

    # Verify summary section
    flat_text = " ".join(str(cell) for row in all_values for cell in row if cell)
    assert "No" in flat_text  # aligned = No
    assert "50%" in flat_text  # coverage_ratio
    assert "partially implements" in flat_text  # summary text

    # Verify discrepancies present
    assert "missing_implementation" in flat_text
    assert "extra_change" in flat_text
    assert "src/login/handler.ts" in flat_text

    # Verify criteria assessment
    assert "fully_met" in flat_text
    assert "not_met" in flat_text
    assert "Error shown for invalid credentials" in flat_text

    # Verify recommendations
    assert "Implement error display" in flat_text
    assert "Verify logger addition" in flat_text


def test_export_without_validation_omits_gaps_sheet(
    export_service: ExcelExportService,
    requirement: Requirement,
    scenarios: list[TestScenario],
    test_cases: list[TestCase],
    candidacy_results: list[AutomationCandidacyResult],
    dedup_results: list[DeduplicationResult],
) -> None:
    path = export_service.export(
        workflow_id="wf-456",
        ticket_id="67890",
        ticket_title="No Gaps Story",
        repository="TTL-QA/voya-playwright-automation",
        automation_profile="python-pytest-playwright-voya",
        requirement=requirement,
        scenarios=scenarios,
        test_cases=test_cases,
        candidacy_results=candidacy_results,
        dedup_results=dedup_results,
        requirement_validation=None,
    )

    wb = load_workbook(str(path))
    assert "Requirement Gaps" not in wb.sheetnames


def test_export_with_aligned_validation(
    export_service: ExcelExportService,
    requirement: Requirement,
    scenarios: list[TestScenario],
    test_cases: list[TestCase],
    candidacy_results: list[AutomationCandidacyResult],
    dedup_results: list[DeduplicationResult],
) -> None:
    """When code is fully aligned, the sheet still appears with positive findings."""
    aligned_result = RequirementValidationResult(
        aligned=True,
        summary="All code changes align with requirements.",
        coverage_ratio=1.0,
        criteria_assessment=[
            AcceptanceCriteriaGap(
                criterion="User can login",
                status=CriteriaStatus.FULLY_MET,
                evidence="handler.ts",
            ),
        ],
    )
    path = export_service.export(
        workflow_id="wf-789",
        ticket_id="11111",
        ticket_title="Aligned Story",
        repository="TTL-QA/voya-playwright-automation",
        automation_profile="python-pytest-playwright-voya",
        requirement=requirement,
        scenarios=scenarios,
        test_cases=test_cases,
        candidacy_results=candidacy_results,
        dedup_results=dedup_results,
        requirement_validation=aligned_result,
    )

    wb = load_workbook(str(path))
    assert "Requirement Gaps" in wb.sheetnames
    ws = wb["Requirement Gaps"]
    flat_text = " ".join(str(cell) for row in ws.iter_rows(values_only=True) for cell in row if cell)
    assert "Yes" in flat_text  # aligned = Yes
    assert "100%" in flat_text
