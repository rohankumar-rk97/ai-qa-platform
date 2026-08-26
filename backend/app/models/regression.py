"""Models for the Regression Selection workflow.

Given a code diff (PR or commit range), the regression selection agent
scores existing tests from the registry for relevance and outputs a
minimal regression suite to run.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from backend.app.models.common import StrictModel


class RegressionRelevance(StrEnum):
    """How relevant a test is to the code change."""

    CRITICAL = "critical"  # Directly tests the changed code path
    HIGH = "high"  # Tests closely related functionality
    MEDIUM = "medium"  # Tests adjacent or dependent features
    LOW = "low"  # Weakly related, unlikely to regress
    NONE = "none"  # No relevance to the change


class ChangedFile(StrictModel):
    """A single file changed in a diff."""

    path: str
    """Repository-relative path of the changed file."""

    change_type: Literal["added", "modified", "deleted", "renamed"]
    """Type of change made to the file."""

    diff_summary: str = ""
    """Condensed summary of what changed (function names, classes, imports)."""

    lines_added: int = 0
    lines_removed: int = 0


class DiffContext(StrictModel):
    """Structured representation of a code diff for regression analysis."""

    repository: str
    """Repository identifier."""

    source_ref: str
    """Source branch or commit (the change being evaluated)."""

    target_ref: str = "main"
    """Target branch (what the change is being merged into)."""

    changed_files: list[ChangedFile] = Field(default_factory=list)
    """List of files changed in the diff."""

    diff_text: str = ""
    """Raw unified diff text (truncated for LLM context)."""

    affected_components: list[str] = Field(default_factory=list)
    """High-level components/modules affected (e.g., 'login', 'accounts')."""

    commit_messages: list[str] = Field(default_factory=list)
    """Commit messages in the diff range for intent understanding."""


class RegistryTestEntry(StrictModel):
    """A test from the registry being evaluated for regression relevance.

    This is a flattened representation of a single test case from the
    test registry YAML files, ready for LLM consumption.
    """

    test_id: str
    """Unique identifier: '{file_path}::{method_name}'."""

    title: str
    """Human-readable test title."""

    file_path: str
    """Repository-relative path to the test file."""

    class_name: str
    """Test class name."""

    method_name: str
    """Test method name."""

    domain: str
    """Functional domain (e.g., 'accounts', 'login')."""

    surface: Literal["ui", "api", "hybrid"]
    """Test surface type."""

    markers: list[str] = Field(default_factory=list)
    """pytest markers (smoke, regression, etc.)."""

    stability: Literal["stable", "flaky", "disabled", "new"] = "stable"
    """Current stability status."""

    covers: list[str] = Field(default_factory=list)
    """Semantic coverage descriptions."""

    keywords: list[str] = Field(default_factory=list)
    """Searchable keywords for matching."""

    page_objects_used: list[str] = Field(default_factory=list)
    """Page object class names used by this test."""


class RegressionCandidate(StrictModel):
    """A single test scored for regression relevance."""

    test_id: str
    """Reference to the RegistryTestEntry.test_id."""

    relevance: RegressionRelevance
    """How relevant this test is to the diff."""

    score: int = Field(ge=0, le=100)
    """Relevance score (0-100). Higher = more relevant to the change."""

    confidence: float = Field(ge=0.0, le=1.0)
    """Confidence in the relevance assessment."""

    reasoning: str
    """Why this test is relevant (or not) to the change."""

    affected_by: list[str] = Field(default_factory=list)
    """Which changed files/components make this test relevant."""

    recommended: bool
    """Whether this test should be included in the regression run."""


class RegressionSelectionResult(StrictModel):
    """Complete output of the regression selection agent."""

    candidates: list[RegressionCandidate] = Field(default_factory=list)
    """All evaluated tests with their scores."""

    summary: str
    """Human-readable summary of the selection rationale."""

    total_tests_evaluated: int = 0
    """How many registry tests were considered."""

    tests_recommended: int = 0
    """How many tests are recommended for the regression run."""

    estimated_run_time_minutes: float | None = None
    """Estimated time to run the recommended tests (if known)."""

    coverage_domains: list[str] = Field(default_factory=list)
    """Functional domains covered by the recommended tests."""


class RegressionSelectionBatch(StrictModel):
    """Wrapper for LLM structured output (matches StructuredAgent pattern)."""

    results: RegressionSelectionResult
