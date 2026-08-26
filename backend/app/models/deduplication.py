"""Deduplication result models for Phase 1 test registry comparison.

The DeduplicationAgent compares generated test cases against the existing
test registry and produces a per-case verdict indicating whether the test
is new, a duplicate, an extension opportunity, or supersedes an existing test.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from backend.app.models.common import StrictModel


class DedupStatus(StrEnum):
    """Outcome of comparing a generated test case against the registry."""

    NEW = "new"
    """No existing test covers this behavior."""

    DUPLICATE = "duplicate"
    """An existing test fully covers this intent."""

    EXTEND = "extend"
    """An existing test partially covers; new scenarios are needed."""

    SUPERSEDE = "supersede"
    """Existing test is weaker/outdated; replace it."""


class DeduplicationResult(StrictModel):
    """Result of deduplication analysis for a single generated test case."""

    test_case_id: str
    dedup_status: DedupStatus
    confidence: float = Field(ge=0.0, le=1.0)
    matching_tests: list[str] = Field(default_factory=list)
    """References to existing tests, e.g. 'test_account_login.py::test_successful_login'."""

    reasoning: str
    """Explanation of why this status was assigned."""

    recommendation: str
    """Actionable suggestion for what to do about the overlap."""
