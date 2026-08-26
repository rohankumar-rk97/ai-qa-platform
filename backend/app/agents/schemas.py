from pydantic import Field

from backend.app.models.automation import AutomationPlan, CodeChange
from backend.app.models.candidacy import AutomationCandidacyResult
from backend.app.models.common import StrictModel
from backend.app.models.deduplication import DeduplicationResult
from backend.app.models.testcase import TestCase, TestScenario


class ScenarioBatch(StrictModel):
    scenarios: list[TestScenario] = Field(min_length=1)


class TestCaseBatch(StrictModel):
    test_cases: list[TestCase] = Field(min_length=1)


class AutomationPlanBatch(StrictModel):
    plans: list[AutomationPlan] = Field(min_length=1)


class CodeChangeBatch(StrictModel):
    changes: list[CodeChange] = Field(min_length=1)


class AutomationSurfaceDecision(StrictModel):
    """Whether a change needs browser coverage.

    The agent only judges the fact; the API-first tie-break is applied in code so the
    policy stays auditable and does not depend on the model honouring it.
    """

    ui_required: bool
    reason: str = Field(min_length=1, max_length=1000)
    confidence: float = Field(ge=0, le=1)


class DeduplicationBatch(StrictModel):
    """Output schema for the DeduplicationAgent."""

    results: list[DeduplicationResult] = Field(min_length=1)


class CandidacyBatch(StrictModel):
    """Output schema for the AutomationCandidacyAgent."""

    results: list[AutomationCandidacyResult] = Field(min_length=1)
