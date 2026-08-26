"""Per-agent scoring functions for live evaluation.

Each scorer compares a predicted output (dict) against the expected ground truth
and returns a list of EvalMetric instances. Scorers are registered in
SCORER_REGISTRY and dispatched by the runner based on AgentTarget.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from evaluation.live.models import AgentTarget, EvalMetric


def _set_overlap(expected: set[str], predicted: set[str]) -> float:
    """Compute Jaccard-like recall: |intersection| / |expected|."""
    if not expected:
        return 1.0
    return len(expected & predicted) / len(expected)


def _precision(expected: set[str], predicted: set[str]) -> float:
    """Compute precision: |intersection| / |predicted|."""
    if not predicted:
        return 0.0
    return len(expected & predicted) / len(predicted)


def _f1(precision: float, recall: float) -> float:
    """Harmonic mean of precision and recall."""
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


# ---------------------------------------------------------------------------
# Requirement Agent Scorer
# ---------------------------------------------------------------------------


def score_requirement(expected: dict[str, Any], predicted: dict[str, Any]) -> list[EvalMetric]:
    """Score requirement extraction: AC precision, recall, hallucination rate."""
    metrics: list[EvalMetric] = []

    # Acceptance criteria comparison (text-level).
    expected_ac = {
        item["text"].strip().lower()
        for item in expected.get("acceptance_criteria", [])
    }
    predicted_ac = {
        item["text"].strip().lower()
        for item in predicted.get("acceptance_criteria", [])
    }

    recall = _set_overlap(expected_ac, predicted_ac)
    precision = _precision(expected_ac, predicted_ac)
    f1 = _f1(precision, recall)

    metrics.append(EvalMetric(name="ac_precision", score=round(precision, 4)))
    metrics.append(EvalMetric(name="ac_recall", score=round(recall, 4)))
    metrics.append(EvalMetric(name="ac_f1", score=round(f1, 4)))

    # Hallucination: predicted ACs not in expected.
    invented = predicted_ac - expected_ac
    hallucination = len(invented) / len(predicted_ac) if predicted_ac else 0.0
    metrics.append(EvalMetric(
        name="hallucination_rate",
        score=round(1.0 - hallucination, 4),
        details=f"{len(invented)} invented ACs out of {len(predicted_ac)}",
    ))

    # Functional requirements overlap (ID-level).
    expected_fr = set(expected.get("functional_requirements", []))
    predicted_fr = set(predicted.get("functional_requirements", []))
    if expected_fr:
        metrics.append(EvalMetric(
            name="functional_req_recall",
            score=round(_set_overlap(expected_fr, predicted_fr), 4),
        ))

    # Ambiguities detection: reward finding them.
    expected_ambiguities = len(expected.get("ambiguities", []))
    predicted_ambiguities = len(predicted.get("ambiguities", []))
    if expected_ambiguities > 0:
        ambiguity_recall = min(predicted_ambiguities / expected_ambiguities, 1.0)
        metrics.append(EvalMetric(
            name="ambiguity_detection",
            score=round(ambiguity_recall, 4),
        ))

    return metrics


# ---------------------------------------------------------------------------
# Test Scenario Agent Scorer
# ---------------------------------------------------------------------------


def score_test_scenario(expected: dict[str, Any], predicted: dict[str, Any]) -> list[EvalMetric]:
    """Score test scenario generation: coverage, diversity, type distribution."""
    metrics: list[EvalMetric] = []

    expected_scenarios = expected.get("scenarios", [])
    predicted_scenarios = predicted.get("scenarios", predicted.get("items", []))

    # Requirement coverage: which requirement_ids are covered.
    expected_req_ids: set[str] = set()
    for s in expected_scenarios:
        expected_req_ids.update(s.get("requirement_ids", []))

    predicted_req_ids: set[str] = set()
    for s in predicted_scenarios:
        predicted_req_ids.update(s.get("requirement_ids", []))

    req_coverage = _set_overlap(expected_req_ids, predicted_req_ids)
    metrics.append(EvalMetric(name="requirement_coverage", score=round(req_coverage, 4)))

    # Count alignment: penalize significantly over- or under-generating.
    expected_count = len(expected_scenarios)
    predicted_count = len(predicted_scenarios)
    if expected_count > 0:
        ratio = predicted_count / expected_count
        count_score = max(0.0, 1.0 - abs(1.0 - ratio) * 0.5)
        metrics.append(EvalMetric(
            name="count_alignment",
            score=round(min(count_score, 1.0), 4),
            details=f"expected={expected_count}, predicted={predicted_count}",
        ))

    # Test type diversity: reward covering multiple test types.
    expected_types = {s.get("test_type") for s in expected_scenarios if s.get("test_type")}
    predicted_types = {s.get("test_type") for s in predicted_scenarios if s.get("test_type")}
    type_coverage = _set_overlap(expected_types, predicted_types)
    metrics.append(EvalMetric(name="type_diversity", score=round(type_coverage, 4)))

    return metrics


# ---------------------------------------------------------------------------
# Test Case Agent Scorer
# ---------------------------------------------------------------------------


def score_test_case(expected: dict[str, Any], predicted: dict[str, Any]) -> list[EvalMetric]:
    """Score test case generation: coverage, priority accuracy, step quality."""
    metrics: list[EvalMetric] = []

    expected_cases = expected.get("test_cases", [])
    predicted_cases = predicted.get("test_cases", predicted.get("items", []))

    # Requirement coverage.
    expected_req_ids: set[str] = set()
    for tc in expected_cases:
        expected_req_ids.update(tc.get("requirement_ids", []))
    predicted_req_ids: set[str] = set()
    for tc in predicted_cases:
        predicted_req_ids.update(tc.get("requirement_ids", []))
    req_coverage = _set_overlap(expected_req_ids, predicted_req_ids)
    metrics.append(EvalMetric(name="requirement_coverage", score=round(req_coverage, 4)))

    # Priority accuracy: compare priority labels where IDs match.
    expected_priorities = {tc["id"]: tc.get("priority") for tc in expected_cases}
    priority_hits = 0
    priority_total = 0
    for tc in predicted_cases:
        exp_priority = expected_priorities.get(tc.get("id"))
        if exp_priority is not None:
            priority_total += 1
            if tc.get("priority") == exp_priority:
                priority_hits += 1
    priority_acc = priority_hits / priority_total if priority_total else 1.0
    metrics.append(EvalMetric(name="priority_accuracy", score=round(priority_acc, 4)))

    # Step completeness: do predicted cases have steps?
    cases_with_steps = sum(1 for tc in predicted_cases if tc.get("steps"))
    step_rate = cases_with_steps / len(predicted_cases) if predicted_cases else 0.0
    metrics.append(EvalMetric(name="step_completeness", score=round(step_rate, 4)))

    # Negative/boundary coverage.
    has_negative = any(tc.get("test_type") == "negative" for tc in predicted_cases)
    has_boundary = any(tc.get("test_type") == "boundary" for tc in predicted_cases)
    metrics.append(EvalMetric(name="negative_coverage", score=1.0 if has_negative else 0.0))
    metrics.append(EvalMetric(name="boundary_coverage", score=1.0 if has_boundary else 0.0))

    # Duplication rate (title-level).
    titles = [tc.get("title", "").strip().lower() for tc in predicted_cases]
    dup_count = len(titles) - len(set(titles))
    dup_rate = dup_count / len(titles) if titles else 0.0
    metrics.append(EvalMetric(
        name="uniqueness",
        score=round(1.0 - dup_rate, 4),
        details=f"{dup_count} duplicate titles",
    ))

    return metrics


# ---------------------------------------------------------------------------
# Independent Review Agent Scorer
# ---------------------------------------------------------------------------


def score_independent_review(
    expected: dict[str, Any], predicted: dict[str, Any]
) -> list[EvalMetric]:
    """Score independent review: pass/fail accuracy, coverage score, quality score."""
    metrics: list[EvalMetric] = []

    # Binary pass/fail agreement.
    expected_passed = expected.get("passed")
    predicted_passed = predicted.get("passed")
    if expected_passed is not None:
        agreement = 1.0 if expected_passed == predicted_passed else 0.0
        metrics.append(EvalMetric(name="pass_fail_agreement", score=agreement))

    # Coverage score accuracy (within tolerance).
    expected_cov = expected.get("coverage_score")
    predicted_cov = predicted.get("coverage_score")
    if expected_cov is not None and predicted_cov is not None:
        cov_diff = abs(float(expected_cov) - float(predicted_cov))
        cov_score = max(0.0, 1.0 - cov_diff)
        metrics.append(EvalMetric(name="coverage_score_accuracy", score=round(cov_score, 4)))

    # Quality score accuracy.
    expected_qual = expected.get("quality_score")
    predicted_qual = predicted.get("quality_score")
    if expected_qual is not None and predicted_qual is not None:
        qual_diff = abs(float(expected_qual) - float(predicted_qual))
        qual_score = max(0.0, 1.0 - qual_diff)
        metrics.append(EvalMetric(name="quality_score_accuracy", score=round(qual_score, 4)))

    # Missing scenarios detection.
    expected_missing = set(expected.get("missing_scenarios", []))
    predicted_missing = set(predicted.get("missing_scenarios", []))
    if expected_missing:
        recall = _set_overlap(expected_missing, predicted_missing)
        metrics.append(EvalMetric(name="missing_scenario_recall", score=round(recall, 4)))

    return metrics


# ---------------------------------------------------------------------------
# Deduplication Agent Scorer
# ---------------------------------------------------------------------------


def score_deduplication(expected: dict[str, Any], predicted: dict[str, Any]) -> list[EvalMetric]:
    """Score deduplication: status accuracy, confidence calibration."""
    metrics: list[EvalMetric] = []

    expected_results = expected.get("results", [])
    predicted_results = predicted.get("results", predicted.get("items", []))

    # Build lookup by test_case_id.
    expected_by_id = {r["test_case_id"]: r for r in expected_results}
    predicted_by_id = {r["test_case_id"]: r for r in predicted_results}

    status_hits = 0
    confidence_diffs: list[float] = []
    matched_count = 0

    for tc_id, exp in expected_by_id.items():
        pred = predicted_by_id.get(tc_id)
        if pred is None:
            continue
        matched_count += 1
        if pred.get("dedup_status") == exp.get("dedup_status"):
            status_hits += 1
        exp_conf = exp.get("confidence", 0.5)
        pred_conf = pred.get("confidence", 0.5)
        confidence_diffs.append(abs(float(exp_conf) - float(pred_conf)))

    if matched_count > 0:
        metrics.append(EvalMetric(
            name="status_accuracy",
            score=round(status_hits / matched_count, 4),
        ))
        avg_conf_diff = sum(confidence_diffs) / len(confidence_diffs)
        metrics.append(EvalMetric(
            name="confidence_calibration",
            score=round(max(0.0, 1.0 - avg_conf_diff), 4),
        ))

    # Coverage: how many expected IDs were evaluated.
    coverage = matched_count / len(expected_by_id) if expected_by_id else 1.0
    metrics.append(EvalMetric(name="id_coverage", score=round(coverage, 4)))

    return metrics


# ---------------------------------------------------------------------------
# Automation Candidacy Agent Scorer
# ---------------------------------------------------------------------------


def score_automation_candidacy(
    expected: dict[str, Any], predicted: dict[str, Any]
) -> list[EvalMetric]:
    """Score automation candidacy: recommendation accuracy, score calibration."""
    metrics: list[EvalMetric] = []

    expected_results = expected.get("results", [])
    predicted_results = predicted.get("results", predicted.get("items", []))

    expected_by_id = {r["test_case_id"]: r for r in expected_results}
    predicted_by_id = {r["test_case_id"]: r for r in predicted_results}

    rec_hits = 0
    candidate_hits = 0
    surface_hits = 0
    score_diffs: list[float] = []
    matched_count = 0

    for tc_id, exp in expected_by_id.items():
        pred = predicted_by_id.get(tc_id)
        if pred is None:
            continue
        matched_count += 1

        if pred.get("recommendation") == exp.get("recommendation"):
            rec_hits += 1
        if pred.get("candidate") == exp.get("candidate"):
            candidate_hits += 1
        if pred.get("surface") == exp.get("surface"):
            surface_hits += 1

        exp_score = exp.get("automation_score", 50)
        pred_score = pred.get("automation_score", 50)
        score_diffs.append(abs(int(exp_score) - int(pred_score)) / 100.0)

    if matched_count > 0:
        metrics.append(EvalMetric(
            name="recommendation_accuracy",
            score=round(rec_hits / matched_count, 4),
        ))
        metrics.append(EvalMetric(
            name="candidate_decision_accuracy",
            score=round(candidate_hits / matched_count, 4),
        ))
        metrics.append(EvalMetric(
            name="surface_accuracy",
            score=round(surface_hits / matched_count, 4),
        ))
        avg_score_diff = sum(score_diffs) / len(score_diffs)
        metrics.append(EvalMetric(
            name="score_calibration",
            score=round(max(0.0, 1.0 - avg_score_diff), 4),
        ))

    coverage = matched_count / len(expected_by_id) if expected_by_id else 1.0
    metrics.append(EvalMetric(name="id_coverage", score=round(coverage, 4)))

    return metrics


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

ScorerFn = Callable[[dict[str, Any], dict[str, Any]], list[EvalMetric]]

SCORER_REGISTRY: dict[AgentTarget, ScorerFn] = {
    AgentTarget.REQUIREMENT: score_requirement,
    AgentTarget.TEST_SCENARIO: score_test_scenario,
    AgentTarget.TEST_CASE: score_test_case,
    AgentTarget.INDEPENDENT_REVIEW: score_independent_review,
    AgentTarget.DEDUPLICATION: score_deduplication,
    AgentTarget.AUTOMATION_CANDIDACY: score_automation_candidacy,
}
