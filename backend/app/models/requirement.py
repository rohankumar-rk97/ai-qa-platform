from pydantic import Field

from backend.app.models.common import StrictModel


class AcceptanceCriterion(StrictModel):
    id: str
    text: str = Field(min_length=1)
    source: str = "ticket"
    uncertainty: str | None = None


class BusinessRule(StrictModel):
    id: str
    text: str = Field(min_length=1)
    source: str
    uncertainty: str | None = None


class Requirement(StrictModel):
    id: str
    ticket_id: str
    summary: str
    description: str
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list)
    functional_requirements: list[str] = Field(default_factory=list)
    business_rules: list[BusinessRule] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    affected_components: list[str] = Field(default_factory=list)
    positive_scenarios: list[str] = Field(default_factory=list)
    negative_scenarios: list[str] = Field(default_factory=list)
    boundary_conditions: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
