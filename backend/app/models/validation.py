from pydantic import Field

from backend.app.models.common import StrictModel


class TestCaseValidationResult(StrictModel):
    passed: bool
    coverage_score: float = Field(ge=0, le=1)
    quality_score: float = Field(ge=0, le=1)
    missing_scenarios: list[str] = Field(default_factory=list)
    duplicate_tests: list[str] = Field(default_factory=list)
    invalid_tests: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class CodeValidationResult(StrictModel):
    passed: bool
    compile_passed: bool = False
    lint_passed: bool = False
    tests_passed: bool = False
    errors: list[str] = Field(default_factory=list)
    attempt: int = Field(default=1, ge=1)


class ExecutionResult(StrictModel):
    command_type: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    test_results: dict[str, int] = Field(default_factory=dict)
    failed_tests: list[str] = Field(default_factory=list)
    duration_seconds: float = Field(ge=0)
    timed_out: bool = False
