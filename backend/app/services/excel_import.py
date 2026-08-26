"""Excel import service for Phase 2 input.

Reads a structured .xlsx workbook (produced by Phase 1 or authored manually)
and validates it against the expected schema. Returns structured data that
the automation_execution workflow can consume directly.

Supports round-trip: exported → human-edited → re-imported.
"""

from __future__ import annotations

import json
import logging
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from backend.app.models.candidacy import (
    AutomationCandidacyResult,
    AutomationRecommendation,
    AutomationSurface,
)
from backend.app.models.common import TestPriority, TestType
from backend.app.models.deduplication import DeduplicationResult, DedupStatus
from backend.app.models.testcase import TestCase, TestStep

_log = logging.getLogger(__name__)

# Required sheets for a valid Phase 2 input
_REQUIRED_SHEETS = {"Summary", "Test Cases"}
# Minimum required columns in the Test Cases sheet
_REQUIRED_TEST_CASE_COLUMNS = {"test_case_id", "title", "priority", "steps"}


class ExcelImportError(ValueError):
    """Raised when the Excel file fails schema validation."""


class ExcelImportResult:
    """Parsed result from an imported Excel workbook."""

    def __init__(
        self,
        *,
        metadata: dict[str, str],
        test_cases: list[TestCase],
        candidacy_results: list[AutomationCandidacyResult],
        dedup_results: list[DeduplicationResult],
    ) -> None:
        self.metadata = metadata
        self.test_cases = test_cases
        self.candidacy_results = candidacy_results
        self.dedup_results = dedup_results

    @property
    def workflow_id(self) -> str | None:
        return self.metadata.get("workflow_id")

    @property
    def ticket_id(self) -> str | None:
        return self.metadata.get("ticket_id")

    @property
    def repository(self) -> str | None:
        return self.metadata.get("repository")

    @property
    def automation_profile(self) -> str | None:
        return self.metadata.get("automation_profile")

    @property
    def automation_candidates(self) -> list[TestCase]:
        """Test cases that are recommended for automation (candidate=Y)."""
        candidate_ids = {r.test_case_id for r in self.candidacy_results if r.candidate}
        if not candidate_ids:
            # If no recommendations sheet, fall back to the automation_candidate field
            return [tc for tc in self.test_cases if tc.automation_candidate]
        return [tc for tc in self.test_cases if tc.id in candidate_ids]


class ExcelImportService:
    """Reads and validates a structured .xlsx for Phase 2 consumption."""

    def import_file(self, path: Path) -> ExcelImportResult:
        """Parse an Excel file and return structured test case data.

        Raises ExcelImportError if the file is malformed or missing required sheets/columns.
        """
        if not path.exists():
            raise ExcelImportError(f"File not found: {path}")
        if not path.suffix.lower() == ".xlsx":
            raise ExcelImportError(f"Unsupported file type: {path.suffix} (expected .xlsx)")

        try:
            wb = load_workbook(str(path), read_only=True, data_only=True)
        except Exception as exc:
            raise ExcelImportError(f"Unable to read Excel file: {exc}") from exc

        # Validate required sheets
        sheet_names = set(wb.sheetnames)
        missing_sheets = _REQUIRED_SHEETS - sheet_names
        if missing_sheets:
            raise ExcelImportError(
                f"Missing required sheet(s): {', '.join(sorted(missing_sheets))}"
            )

        try:
            metadata = self._parse_summary(wb["Summary"])
            test_cases = self._parse_test_cases(wb["Test Cases"])
            candidacy_results = (
                self._parse_recommendations(wb["Automation Recommendations"])
                if "Automation Recommendations" in sheet_names
                else []
            )
            dedup_results = (
                self._parse_dedup(wb["Deduplication Report"])
                if "Deduplication Report" in sheet_names
                else []
            )
        finally:
            wb.close()

        _log.info(
            "Excel imported",
            extra={
                "path": str(path),
                "test_cases": len(test_cases),
                "candidacy_results": len(candidacy_results),
            },
        )

        return ExcelImportResult(
            metadata=metadata,
            test_cases=test_cases,
            candidacy_results=candidacy_results,
            dedup_results=dedup_results,
        )

    # ──────────────────────────────────────────────────────────────────────
    # Sheet parsers
    # ──────────────────────────────────────────────────────────────────────

    def _parse_summary(self, ws: Worksheet) -> dict[str, str]:
        """Parse the Summary sheet (key-value pairs)."""
        metadata: dict[str, str] = {}
        for row in ws.iter_rows(min_row=2, max_col=2, values_only=True):
            if row[0] is not None:
                metadata[str(row[0]).strip()] = str(row[1]).strip() if row[1] else ""
        return metadata

    def _parse_test_cases(self, ws: Worksheet) -> list[TestCase]:
        """Parse the Test Cases sheet into TestCase models."""
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            raise ExcelImportError("Test Cases sheet is empty")

        headers = [str(h).strip().lower() if h else "" for h in rows[0]]
        missing_cols = _REQUIRED_TEST_CASE_COLUMNS - set(headers)
        if missing_cols:
            raise ExcelImportError(
                f"Test Cases sheet missing required column(s): {', '.join(sorted(missing_cols))}"
            )

        col_idx = {name: idx for idx, name in enumerate(headers)}
        test_cases: list[TestCase] = []

        for row_num, row in enumerate(rows[1:], start=2):
            try:
                tc = self._row_to_test_case(row, col_idx, row_num)
                if tc is not None:
                    test_cases.append(tc)
            except Exception as exc:
                raise ExcelImportError(
                    f"Error parsing Test Cases row {row_num}: {exc}"
                ) from exc

        if not test_cases:
            raise ExcelImportError("Test Cases sheet contains no valid test cases")

        return test_cases

    def _row_to_test_case(
        self, row: tuple[Any, ...], col_idx: dict[str, int], row_num: int
    ) -> TestCase | None:
        """Convert a single row to a TestCase model. Returns None for empty rows."""
        test_case_id = _cell_str(row, col_idx, "test_case_id")
        if not test_case_id:
            return None

        title = _cell_str(row, col_idx, "title")
        if not title:
            raise ExcelImportError(f"Row {row_num}: title is required")

        # Parse steps from JSON
        steps_raw = _cell_str(row, col_idx, "steps")
        steps = self._parse_steps(steps_raw, row_num)

        # Parse priority with fallback
        priority_raw = _cell_str(row, col_idx, "priority").upper()
        priority = _safe_enum(TestPriority, priority_raw, default=TestPriority.P2)

        # Parse test_type with fallback
        test_type_raw = _cell_str(row, col_idx, "test_type").lower()
        test_type = _safe_enum(TestType, test_type_raw, default=TestType.FUNCTIONAL)

        # Optional fields
        scenario_id = _cell_str(row, col_idx, "scenario_id") or "S-UNKNOWN"
        preconditions_raw = _cell_str(row, col_idx, "preconditions")
        preconditions = (
            [p.strip() for p in preconditions_raw.split(";") if p.strip()]
            if preconditions_raw
            else []
        )
        expected_result = (
            _cell_str(row, col_idx, "expected_result")
            or (steps[-1].expected_result if steps else "")
        )
        test_data_raw = _cell_str(row, col_idx, "test_data")
        test_data = json.loads(test_data_raw) if test_data_raw else {}
        automation_candidate_raw = _cell_str(row, col_idx, "automation_candidate").upper()
        automation_candidate = automation_candidate_raw in {"Y", "YES", "TRUE", "1"}
        risk = _cell_str(row, col_idx, "risk") or None

        # requirement_ids is required (min_length=1) on TestCase but not stored
        # in the Test Cases sheet (it's in the Requirements sheet). Use a placeholder
        # reference so the model validates; the workflow can enrich later.
        requirement_ids_raw = _cell_str(row, col_idx, "requirement_ids")
        requirement_ids = (
            [r.strip() for r in requirement_ids_raw.split(",") if r.strip()]
            if requirement_ids_raw
            else ["IMPORTED"]
        )

        return TestCase(
            id=test_case_id,
            scenario_id=scenario_id,
            title=title,
            requirement_ids=requirement_ids,
            priority=priority,
            test_type=test_type,
            preconditions=preconditions,
            test_data=test_data,
            steps=steps,
            expected_result=expected_result,
            automation_candidate=automation_candidate,
            risk=risk,
        )

    def _parse_steps(self, steps_raw: str, row_num: int) -> list[TestStep]:
        """Parse steps from JSON string."""
        if not steps_raw:
            raise ExcelImportError(f"Row {row_num}: steps cannot be empty")

        try:
            steps_data = json.loads(steps_raw)
        except json.JSONDecodeError as exc:
            raise ExcelImportError(f"Row {row_num}: invalid JSON in steps column: {exc}") from exc

        if not isinstance(steps_data, list) or not steps_data:
            raise ExcelImportError(f"Row {row_num}: steps must be a non-empty JSON array")

        steps: list[TestStep] = []
        for i, step in enumerate(steps_data, start=1):
            if not isinstance(step, dict):
                raise ExcelImportError(f"Row {row_num}: step {i} must be a JSON object")
            action = step.get("action", "")
            expected = step.get("expected", step.get("expected_result", ""))
            if not action:
                raise ExcelImportError(f"Row {row_num}: step {i} missing 'action' field")
            steps.append(TestStep(order=i, action=action, expected_result=expected or "N/A"))

        return steps

    def _parse_recommendations(self, ws: Worksheet) -> list[AutomationCandidacyResult]:
        """Parse the Automation Recommendations sheet."""
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return []

        headers = [str(h).strip().lower() if h else "" for h in rows[0]]
        col_idx = {name: idx for idx, name in enumerate(headers)}
        results: list[AutomationCandidacyResult] = []

        for row in rows[1:]:
            test_case_id = _cell_str(row, col_idx, "test_case_id")
            if not test_case_id:
                continue

            score = int(_cell_str(row, col_idx, "automation_score") or "0")
            candidate_raw = _cell_str(row, col_idx, "candidate").upper()
            candidate = candidate_raw in {"Y", "YES", "TRUE", "1"}
            surface = _safe_enum(
                AutomationSurface,
                _cell_str(row, col_idx, "surface").lower(),
                default=AutomationSurface.UI,
            )
            recommendation = _safe_enum(
                AutomationRecommendation,
                _cell_str(row, col_idx, "recommendation").lower(),
                default=AutomationRecommendation.MANUAL_ONLY,
            )
            reasoning = _cell_str(row, col_idx, "reasoning")
            factors_for_raw = _cell_str(row, col_idx, "factors_for")
            factors_against_raw = _cell_str(row, col_idx, "factors_against")
            confidence = float(_cell_str(row, col_idx, "confidence") or "0.5")
            suggested_file = _cell_str(row, col_idx, "suggested_file") or None
            reusable_pos = _split_csv(_cell_str(row, col_idx, "reusable_page_objects"))
            new_pos = _split_csv(_cell_str(row, col_idx, "new_page_objects_needed"))

            results.append(
                AutomationCandidacyResult(
                    test_case_id=test_case_id,
                    automation_score=score,
                    factors_for=_split_csv(factors_for_raw),
                    factors_against=_split_csv(factors_against_raw),
                    confidence=confidence,
                    candidate=candidate,
                    surface=surface,
                    recommendation=recommendation,
                    reasoning=reasoning,
                    suggested_test_file=suggested_file,
                    reusable_page_objects=reusable_pos,
                    new_page_objects_needed=new_pos,
                )
            )

        return results

    def _parse_dedup(self, ws: Worksheet) -> list[DeduplicationResult]:
        """Parse the Deduplication Report sheet."""
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return []

        headers = [str(h).strip().lower() if h else "" for h in rows[0]]
        col_idx = {name: idx for idx, name in enumerate(headers)}
        results: list[DeduplicationResult] = []

        for row in rows[1:]:
            test_case_id = _cell_str(row, col_idx, "test_case_id")
            if not test_case_id:
                continue

            dedup_status = _safe_enum(
                DedupStatus,
                _cell_str(row, col_idx, "dedup_status").lower(),
                default=DedupStatus.NEW,
            )
            confidence = float(_cell_str(row, col_idx, "confidence") or "0.5")
            matching_tests = _split_csv(_cell_str(row, col_idx, "matching_tests"))
            reasoning = _cell_str(row, col_idx, "reasoning")
            recommendation = _cell_str(row, col_idx, "action_recommendation")

            results.append(
                DeduplicationResult(
                    test_case_id=test_case_id,
                    dedup_status=dedup_status,
                    confidence=confidence,
                    matching_tests=matching_tests,
                    reasoning=reasoning,
                    recommendation=recommendation,
                )
            )

        return results


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────


def _cell_str(row: tuple[Any, ...], col_idx: dict[str, int], column: str) -> str:
    """Safely extract a cell value as a stripped string."""
    idx = col_idx.get(column)
    if idx is None or idx >= len(row) or row[idx] is None:
        return ""
    return str(row[idx]).strip()


def _split_csv(value: str) -> list[str]:
    """Split a comma-separated string into a list, filtering empties."""
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


_E = TypeVar("_E", bound=StrEnum)


def _safe_enum(enum_type: type[_E], value: str, *, default: _E) -> _E:  # noqa: UP047
    """Attempt to parse an enum value, returning default on failure."""
    if not value:
        return default
    try:
        return enum_type(value)
    except ValueError:
        return default
