"""Dataset fixture schemas and validation for live evaluation.

Each fixture file is a JSON document conforming to a per-agent schema.
This module provides Pydantic models for validation and loading utilities
that ensure fixtures are well-formed before evaluation begins.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import structlog
from backend.app.models.common import StrictModel
from pydantic import Field

from evaluation.live.models import AgentTarget

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Base fixture schema
# ---------------------------------------------------------------------------


class EvalFixtureBase(StrictModel):
    """Common fields for all live evaluation fixtures."""

    schema_version: str = "1.0.0"
    id: str = Field(min_length=1)
    description: str = ""
    tags: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Requirement Agent fixture
# ---------------------------------------------------------------------------


class RequirementFixtureInput(StrictModel):
    """Input to the RequirementAgent for evaluation."""

    ticket_id: str
    ticket: str = Field(min_length=10)
    context: list[dict[str, Any]] = Field(default_factory=list)


class RequirementFixtureExpected(StrictModel):
    """Expected output from the RequirementAgent."""

    acceptance_criteria: list[dict[str, str]] = Field(default_factory=list)
    functional_requirements: list[str] = Field(default_factory=list)
    business_rules: list[dict[str, str]] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)


class RequirementFixture(EvalFixtureBase):
    """Full fixture for RequirementAgent evaluation."""

    input: RequirementFixtureInput
    expected: RequirementFixtureExpected


# ---------------------------------------------------------------------------
# Test Scenario Agent fixture
# ---------------------------------------------------------------------------


class TestScenarioFixtureInput(StrictModel):
    """Input to the TestScenarioAgent for evaluation."""

    requirement: dict[str, Any]
    context: list[dict[str, Any]] = Field(default_factory=list)


class TestScenarioFixtureExpected(StrictModel):
    """Expected output from the TestScenarioAgent."""

    scenarios: list[dict[str, Any]] = Field(min_length=1)


class TestScenarioFixture(EvalFixtureBase):
    """Full fixture for TestScenarioAgent evaluation."""

    input: TestScenarioFixtureInput
    expected: TestScenarioFixtureExpected


# ---------------------------------------------------------------------------
# Test Case Agent fixture
# ---------------------------------------------------------------------------


class TestCaseFixtureInput(StrictModel):
    """Input to the TestCaseAgent for evaluation."""

    requirement: dict[str, Any]
    scenarios: list[dict[str, Any]] = Field(min_length=1)
    feedback: list[str] = Field(default_factory=list)


class TestCaseFixtureExpected(StrictModel):
    """Expected output from the TestCaseAgent."""

    test_cases: list[dict[str, Any]] = Field(min_length=1)


class TestCaseFixture(EvalFixtureBase):
    """Full fixture for TestCaseAgent evaluation."""

    input: TestCaseFixtureInput
    expected: TestCaseFixtureExpected


# ---------------------------------------------------------------------------
# Independent Review Agent fixture
# ---------------------------------------------------------------------------


class IndependentReviewFixtureInput(StrictModel):
    """Input to the IndependentReviewAgent for evaluation."""

    requirement: dict[str, Any]
    scenarios: list[dict[str, Any]] = Field(min_length=1)
    test_cases: list[dict[str, Any]] = Field(min_length=1)


class IndependentReviewFixtureExpected(StrictModel):
    """Expected output from the IndependentReviewAgent."""

    passed: bool
    coverage_score: float = Field(ge=0, le=1)
    quality_score: float = Field(ge=0, le=1)
    missing_scenarios: list[str] = Field(default_factory=list)
    duplicate_tests: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class IndependentReviewFixture(EvalFixtureBase):
    """Full fixture for IndependentReviewAgent evaluation."""

    input: IndependentReviewFixtureInput
    expected: IndependentReviewFixtureExpected


# ---------------------------------------------------------------------------
# Deduplication Agent fixture
# ---------------------------------------------------------------------------


class DeduplicationFixtureInput(StrictModel):
    """Input to the DeduplicationAgent for evaluation."""

    test_cases: list[dict[str, Any]] = Field(min_length=1)
    registry_entries: list[dict[str, Any]] = Field(default_factory=list)


class DeduplicationFixtureExpected(StrictModel):
    """Expected output from the DeduplicationAgent."""

    results: list[dict[str, Any]] = Field(min_length=1)


class DeduplicationFixture(EvalFixtureBase):
    """Full fixture for DeduplicationAgent evaluation."""

    input: DeduplicationFixtureInput
    expected: DeduplicationFixtureExpected


# ---------------------------------------------------------------------------
# Automation Candidacy Agent fixture
# ---------------------------------------------------------------------------


class AutomationCandidacyFixtureInput(StrictModel):
    """Input to the AutomationCandidacyAgent for evaluation."""

    test_cases: list[dict[str, Any]] = Field(min_length=1)
    dedup_results: list[dict[str, Any]] = Field(default_factory=list)
    registry_entries: list[dict[str, Any]] = Field(default_factory=list)
    automation_profile: str = "python-pytest-playwright"


class AutomationCandidacyFixtureExpected(StrictModel):
    """Expected output from the AutomationCandidacyAgent."""

    results: list[dict[str, Any]] = Field(min_length=1)


class AutomationCandidacyFixture(EvalFixtureBase):
    """Full fixture for AutomationCandidacyAgent evaluation."""

    input: AutomationCandidacyFixtureInput
    expected: AutomationCandidacyFixtureExpected


# ---------------------------------------------------------------------------
# Registry and validation
# ---------------------------------------------------------------------------

_FIXTURE_SCHEMAS: dict[AgentTarget, type[EvalFixtureBase]] = {
    AgentTarget.REQUIREMENT: RequirementFixture,
    AgentTarget.TEST_SCENARIO: TestScenarioFixture,
    AgentTarget.TEST_CASE: TestCaseFixture,
    AgentTarget.INDEPENDENT_REVIEW: IndependentReviewFixture,
    AgentTarget.DEDUPLICATION: DeduplicationFixture,
    AgentTarget.AUTOMATION_CANDIDACY: AutomationCandidacyFixture,
}


def validate_fixture(
    agent_target: AgentTarget, data: dict[str, Any]
) -> EvalFixtureBase:
    """Validate a raw dict against the expected fixture schema.

    Raises:
        ValueError: If the data does not conform to the schema.
    """
    schema = _FIXTURE_SCHEMAS.get(agent_target)
    if schema is None:
        raise ValueError(f"No fixture schema for agent target: {agent_target.value}")
    return schema.model_validate(data)


def load_and_validate_fixtures(
    agent_target: AgentTarget, dataset_dir: Path
) -> list[dict[str, Any]]:
    """Load all JSON fixtures from a directory and validate them.

    Returns validated fixture data as dicts. Logs warnings for invalid
    files but does not abort the entire run.
    """
    valid: list[dict[str, Any]] = []
    if not dataset_dir.is_dir():
        logger.warning("fixture_dir_not_found", path=str(dataset_dir))
        return valid

    for file in sorted(dataset_dir.glob("*.json")):
        if file.name.startswith("_"):
            continue
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            validate_fixture(agent_target, data)
            valid.append(data)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning(
                "invalid_fixture",
                file=str(file),
                error=str(exc),
            )
    return valid
