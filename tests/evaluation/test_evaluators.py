"""Evaluation harness unit tests."""

from __future__ import annotations

import json
from pathlib import Path

from evaluation.evaluators.automation_evaluator import (
    evaluate_automation_case,
    evaluate_automation_dataset,
)
from evaluation.evaluators.requirement_evaluator import (
    evaluate_requirement_case,
    evaluate_requirement_dataset,
)
from evaluation.evaluators.testcase_evaluator import (
    evaluate_testcase_case,
    evaluate_testcase_dataset,
)

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "evaluation" / "datasets"


def test_requirement_evaluator_detects_hallucination() -> None:
    case = json.loads((DATASETS / "requirements" / "v1_login_mfa.json").read_text(encoding="utf-8"))
    result = evaluate_requirement_case(case)
    assert result["completeness"] < 1.0
    assert result["hallucination_rate"] > 0


def test_requirement_dataset_summary() -> None:
    summary = evaluate_requirement_dataset(DATASETS / "requirements")["summary"]
    assert summary["count"] >= 2
    assert 0 <= summary["accuracy"] <= 1


def test_testcase_evaluator_coverage() -> None:
    case = json.loads(
        (DATASETS / "test_cases" / "v1_coupon_cases.json").read_text(encoding="utf-8")
    )
    result = evaluate_testcase_case(case)
    assert result["requirement_coverage"] == 1.0
    assert result["negative_coverage"] == 1.0
    assert result["boundary_coverage"] == 1.0
    assert result["priority_accuracy"] == 1.0


def test_automation_evaluator_perfect_match() -> None:
    case = json.loads(
        (DATASETS / "automation" / "v1_coupon_automation.json").read_text(encoding="utf-8")
    )
    result = evaluate_automation_case(case)
    assert result["compilation"] == 1.0
    assert result["test_execution"] == 1.0
    assert result["framework_compliance"] == 1.0
    assert result["reuse"] == 1.0


def test_dataset_runners() -> None:
    assert evaluate_testcase_dataset(DATASETS / "test_cases")["summary"]["count"] >= 1
    assert evaluate_automation_dataset(DATASETS / "automation")["summary"]["count"] >= 1
