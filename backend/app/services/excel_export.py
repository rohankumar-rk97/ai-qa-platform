"""Excel export service for Phase 1 output.

Generates a multi-sheet .xlsx workbook from the TestGenerationState artifacts:
  Sheet 1: Summary — workflow metadata
  Sheet 2: Requirements — structured requirement data
  Sheet 3: Requirement Gaps — validation findings (when available)
  Sheet 4: Scenarios — test scenarios
  Sheet 5: Test Cases — primary test case data
  Sheet 6: Automation Recommendations — candidacy scoring results
  Sheet 7: Deduplication Report — dedup analysis results

The exported Excel serves as the decoupling contract between Phase 1 and Phase 2.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from backend.app.models.candidacy import AutomationCandidacyResult
from backend.app.models.deduplication import DeduplicationResult
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.testcase import TestCase, TestScenario

_log = logging.getLogger(__name__)

# Header styling
_HEADER_FONT = Font(bold=True, size=11)
_HEADER_FILL = PatternFill(start_color="E8F5E9", end_color="E8F5E9", fill_type="solid")
_HEADER_ALIGNMENT = Alignment(horizontal="left", vertical="center", wrap_text=True)

# Schema version for forward compatibility
EXCEL_SCHEMA_VERSION = "1.0"


class ExcelExportError(ValueError):
    """Raised when export fails due to invalid or missing data."""


class ExcelExportService:
    """Generates a structured multi-sheet .xlsx from Phase 1 workflow artifacts."""

    def __init__(self, output_dir: Path) -> None:
        self._output_dir = output_dir
        self._output_dir.mkdir(parents=True, exist_ok=True)

    def export(
        self,
        *,
        workflow_id: str,
        ticket_id: str,
        ticket_title: str,
        repository: str,
        automation_profile: str,
        requirement: Requirement,
        scenarios: list[TestScenario],
        test_cases: list[TestCase],
        candidacy_results: list[AutomationCandidacyResult],
        dedup_results: list[DeduplicationResult],
        requirement_validation: RequirementValidationResult | None = None,
    ) -> Path:
        """Export all Phase 1 artifacts to a structured Excel workbook.

        Returns the Path to the generated .xlsx file.
        """
        if not test_cases:
            raise ExcelExportError("Cannot export: no test cases to write")

        wb = Workbook()
        # Remove default sheet
        wb.remove(wb.active)

        self._write_summary_sheet(
            wb,
            workflow_id=workflow_id,
            ticket_id=ticket_id,
            ticket_title=ticket_title,
            repository=repository,
            automation_profile=automation_profile,
            test_cases=test_cases,
            candidacy_results=candidacy_results,
            dedup_results=dedup_results,
        )
        self._write_requirements_sheet(wb, requirement)
        if requirement_validation is not None:
            self._write_requirement_gaps_sheet(wb, requirement_validation)
        self._write_scenarios_sheet(wb, scenarios)
        self._write_test_cases_sheet(wb, test_cases)
        self._write_recommendations_sheet(wb, candidacy_results)
        self._write_dedup_sheet(wb, dedup_results)

        filename = f"{ticket_id}_test_cases_{datetime.now(UTC).strftime('%Y-%m-%d')}.xlsx"
        output_path = self._output_dir / filename
        wb.save(str(output_path))
        _log.info(
            "Excel exported",
            extra={
                "workflow_id": workflow_id,
                "path": str(output_path),
                "test_cases": len(test_cases),
            },
        )
        return output_path

    # ──────────────────────────────────────────────────────────────────────
    # Sheet writers
    # ──────────────────────────────────────────────────────────────────────

    def _write_summary_sheet(
        self,
        wb: Workbook,
        *,
        workflow_id: str,
        ticket_id: str,
        ticket_title: str,
        repository: str,
        automation_profile: str,
        test_cases: list[TestCase],
        candidacy_results: list[AutomationCandidacyResult],
        dedup_results: list[DeduplicationResult],
    ) -> None:
        ws = wb.create_sheet("Summary")
        candidates = sum(1 for r in candidacy_results if r.candidate)
        duplicates = sum(1 for r in dedup_results if r.dedup_status.value == "duplicate")

        rows = [
            ("schema_version", EXCEL_SCHEMA_VERSION),
            ("workflow_id", workflow_id),
            ("ticket_id", ticket_id),
            ("ticket_title", ticket_title),
            ("repository", repository),
            ("automation_profile", automation_profile),
            ("generated_at", datetime.now(UTC).isoformat()),
            ("total_test_cases", len(test_cases)),
            ("automation_candidates", candidates),
            ("duplicates_found", duplicates),
        ]
        _write_header(ws, ["Field", "Value"])
        for row in rows:
            ws.append(list(row))

    def _write_requirements_sheet(self, wb: Workbook, requirement: Requirement) -> None:
        ws = wb.create_sheet("Requirements")
        headers = [
            "requirement_id",
            "summary",
            "description",
            "acceptance_criteria",
            "affected_components",
            "dependencies",
            "ambiguities",
        ]
        _write_header(ws, headers)
        ws.append([
            requirement.id,
            requirement.summary,
            requirement.description,
            json.dumps([ac.model_dump(mode="json") for ac in requirement.acceptance_criteria]),
            ", ".join(requirement.affected_components),
            ", ".join(requirement.dependencies),
            ", ".join(requirement.ambiguities),
        ])

    def _write_requirement_gaps_sheet(
        self, wb: Workbook, validation: RequirementValidationResult
    ) -> None:
        """Write the Requirement Gaps sheet with validation findings.

        Includes:
          - Summary row (aligned, coverage_ratio, narrative summary)
          - Discrepancies table (code vs requirement mismatches)
          - Criteria assessment table (per-criterion fulfilment status)
          - Recommendations list
        """
        ws = wb.create_sheet("Requirement Gaps")

        # ── Summary section ──
        _write_section_header(ws, "Validation Summary")
        ws.append(["Overall Aligned", "Yes" if validation.aligned else "No"])
        ws.append(["Coverage Ratio", f"{validation.coverage_ratio:.0%}"])
        ws.append(["Summary", validation.summary])
        if validation.extra_changes_summary:
            ws.append(["Extra Changes", validation.extra_changes_summary])
        ws.append([])  # Blank row separator

        # ── Discrepancies section ──
        if validation.discrepancies:
            _write_section_header(ws, "Discrepancies")
            disc_headers = [
                "kind",
                "severity",
                "file_path",
                "description",
                "related_requirement",
            ]
            ws.append(disc_headers)
            # Style the sub-header
            row_num = ws.max_row
            for cell in ws[row_num]:
                cell.font = _HEADER_FONT
            for disc in validation.discrepancies:
                ws.append([
                    disc.kind.value,
                    disc.severity.value,
                    disc.file_path,
                    disc.description,
                    disc.related_requirement or "",
                ])
            ws.append([])  # Blank row separator

        # ── Criteria Assessment section ──
        if validation.criteria_assessment:
            _write_section_header(ws, "Acceptance Criteria Assessment")
            criteria_headers = ["criterion", "status", "evidence", "gap_description"]
            ws.append(criteria_headers)
            row_num = ws.max_row
            for cell in ws[row_num]:
                cell.font = _HEADER_FONT
            for criterion in validation.criteria_assessment:
                ws.append([
                    criterion.criterion,
                    criterion.status.value,
                    criterion.evidence,
                    criterion.gap_description,
                ])
            ws.append([])  # Blank row separator

        # ── Recommendations section ──
        if validation.recommendations:
            _write_section_header(ws, "Recommendations")
            for i, rec in enumerate(validation.recommendations, 1):
                ws.append([f"{i}.", rec])

    def _write_scenarios_sheet(self, wb: Workbook, scenarios: list[TestScenario]) -> None:
        ws = wb.create_sheet("Scenarios")
        headers = [
            "scenario_id",
            "title",
            "description",
            "test_type",
            "requirement_ids",
            "rationale",
        ]
        _write_header(ws, headers)
        for scenario in scenarios:
            ws.append([
                scenario.id,
                scenario.title,
                scenario.description,
                scenario.test_type.value,
                ", ".join(scenario.requirement_ids),
                scenario.rationale,
            ])

    def _write_test_cases_sheet(self, wb: Workbook, test_cases: list[TestCase]) -> None:
        ws = wb.create_sheet("Test Cases")
        headers = [
            "test_case_id",
            "title",
            "scenario_id",
            "priority",
            "test_type",
            "preconditions",
            "steps",
            "expected_result",
            "test_data",
            "automation_candidate",
            "risk",
        ]
        _write_header(ws, headers)
        for tc in test_cases:
            steps_json = json.dumps(
                [{"action": s.action, "expected": s.expected_result} for s in tc.steps]
            )
            ws.append([
                tc.id,
                tc.title,
                tc.scenario_id,
                tc.priority.value,
                tc.test_type.value,
                "; ".join(tc.preconditions),
                steps_json,
                tc.expected_result,
                json.dumps(tc.test_data) if tc.test_data else "",
                "Y" if tc.automation_candidate else "N",
                tc.risk or "",
            ])

    def _write_recommendations_sheet(
        self, wb: Workbook, results: list[AutomationCandidacyResult]
    ) -> None:
        ws = wb.create_sheet("Automation Recommendations")
        headers = [
            "test_case_id",
            "automation_score",
            "candidate",
            "surface",
            "recommendation",
            "reasoning",
            "factors_for",
            "factors_against",
            "confidence",
            "suggested_file",
            "reusable_page_objects",
            "new_page_objects_needed",
        ]
        _write_header(ws, headers)
        for r in results:
            ws.append([
                r.test_case_id,
                r.automation_score,
                "Y" if r.candidate else "N",
                r.surface.value,
                r.recommendation.value,
                r.reasoning,
                ", ".join(r.factors_for),
                ", ".join(r.factors_against),
                r.confidence,
                r.suggested_test_file or "",
                ", ".join(r.reusable_page_objects),
                ", ".join(r.new_page_objects_needed),
            ])

    def _write_dedup_sheet(self, wb: Workbook, results: list[DeduplicationResult]) -> None:
        ws = wb.create_sheet("Deduplication Report")
        headers = [
            "test_case_id",
            "dedup_status",
            "confidence",
            "matching_tests",
            "reasoning",
            "action_recommendation",
        ]
        _write_header(ws, headers)
        for r in results:
            ws.append([
                r.test_case_id,
                r.dedup_status.value,
                r.confidence,
                ", ".join(r.matching_tests),
                r.reasoning,
                r.recommendation,
            ])


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────


def _write_header(ws: Worksheet, headers: list[str]) -> None:
    """Write a styled header row to the worksheet."""
    ws.append(headers)
    for cell in ws[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGNMENT


def _write_section_header(ws: Worksheet, title: str) -> None:
    """Write a bold section title row in a multi-section sheet."""
    ws.append([title])
    row_num = ws.max_row
    ws.cell(row=row_num, column=1).font = Font(bold=True, size=12)
