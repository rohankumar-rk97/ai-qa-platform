from enum import StrEnum

from pydantic import Field, model_validator

from backend.app.models.common import StrictModel
from backend.app.models.requirement import Requirement
from backend.app.models.testcase import TestCase
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
    TestCaseValidationResult,
)


class ChangeType(StrEnum):
    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"


class AutomationPlan(StrictModel):
    test_case_id: str
    framework: str
    reusable_components: list[str] = Field(default_factory=list)
    files_to_modify: list[str] = Field(default_factory=list)
    files_to_create: list[str] = Field(default_factory=list)
    methods_to_reuse: list[str] = Field(default_factory=list)
    methods_to_create: list[str] = Field(default_factory=list)
    implementation_steps: list[str] = Field(min_length=1)


class CodeChange(StrictModel):
    path: str
    change_type: ChangeType
    unified_diff: str
    lines_added: int = Field(default=0, ge=0)
    lines_removed: int = Field(default=0, ge=0)
    rationale: str

    @model_validator(mode="after")
    def safe_path(self) -> "CodeChange":
        if self.path.startswith(("/", "~")) or ".." in self.path.split("/"):
            raise ValueError("Code change path must be repository-relative")
        return self


class PullRequestContext(StrictModel):
    """Bounded, typed workflow artifacts permitted in a pull request description."""

    workflow_id: str = Field(min_length=1, max_length=128)
    ticket_id: str = Field(min_length=1, max_length=128)
    requirement: Requirement
    test_cases: list[TestCase] = Field(max_length=500)
    test_validation: TestCaseValidationResult
    automation_plans: list[AutomationPlan] = Field(max_length=500)
    code_changes: list[CodeChange] = Field(max_length=500)
    code_validation: CodeValidationResult
    execution_result: ExecutionResult


class GitChange(StrictModel):
    branch: str
    commit_sha: str | None = None
    remote_url: str | None = None
    diff: str


class PullRequest(StrictModel):
    id: str
    url: str
    title: str
    source_branch: str
    target_branch: str
    status: str
