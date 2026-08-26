from typing import Any

from pydantic import Field, model_validator

from backend.app.models.common import StrictModel, TestPriority, TestType


class TestScenario(StrictModel):
    id: str
    title: str = Field(min_length=3)
    description: str
    requirement_ids: list[str] = Field(min_length=1)
    test_type: TestType
    rationale: str


class TestStep(StrictModel):
    order: int = Field(ge=1)
    action: str = Field(min_length=1)
    expected_result: str = Field(min_length=1)


class TestCase(StrictModel):
    id: str
    scenario_id: str
    title: str = Field(min_length=3)
    requirement_ids: list[str] = Field(min_length=1)
    priority: TestPriority
    test_type: TestType
    preconditions: list[str] = Field(default_factory=list)
    test_data: dict[str, Any] = Field(default_factory=dict)
    steps: list[TestStep] = Field(min_length=1)
    expected_result: str = Field(min_length=1)
    automation_candidate: bool
    risk: str | None = None

    @model_validator(mode="after")
    def unique_step_order(self) -> "TestCase":
        orders = [step.order for step in self.steps]
        if len(orders) != len(set(orders)):
            raise ValueError("Test step order values must be unique")
        return self
