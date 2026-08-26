"""Automation candidacy scoring models for Phase 1.

The AutomationCandidacyAgent evaluates each generated test case against a
weighted scoring rubric and produces a recommendation on whether/how to
automate it. This feeds into the Excel export and guides Phase 2 filtering.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from backend.app.models.common import StrictModel


class AutomationSurface(StrEnum):
    """Where the test should be automated."""

    UI = "ui"
    API = "api"
    HYBRID = "hybrid"


class AutomationRecommendation(StrEnum):
    """Actionable automation recommendation per test case."""

    AUTOMATE_UI = "automate_ui"
    """Full UI automation via Playwright."""

    AUTOMATE_API = "automate_api"
    """API-level test is sufficient."""

    AUTOMATE_HYBRID = "automate_hybrid"
    """API setup + UI verification."""

    EXTEND_EXISTING = "extend_existing"
    """Add scenarios to an existing test file."""

    MANUAL_ONLY = "manual_only"
    """Keep as manual test case."""

    DEFER = "defer"
    """Automate later when feature stabilizes."""


class AutomationCandidacyResult(StrictModel):
    """Scoring result for a single test case's automation candidacy."""

    test_case_id: str

    # Scoring
    automation_score: int = Field(ge=0, le=100)
    """Weighted score from 0-100 based on the scoring rubric."""

    factors_for: list[str] = Field(default_factory=list)
    """Applied positive factors that contributed to the score."""

    factors_against: list[str] = Field(default_factory=list)
    """Applied negative factors that reduced the score."""

    confidence: float = Field(ge=0.0, le=1.0)
    """Agent's confidence in the assessment."""

    # Decision
    candidate: bool
    """Final yes/no decision on whether to automate."""

    surface: AutomationSurface
    """Where to automate: ui, api, or hybrid."""

    # Recommendation
    recommendation: AutomationRecommendation
    """Specific actionable recommendation."""

    reasoning: str
    """Human-readable explanation of the decision."""

    # Context for Phase 2
    suggested_test_file: str | None = None
    """Suggested file path where this test should live in the target repo."""

    reusable_page_objects: list[str] = Field(default_factory=list)
    """Existing page objects that can be leveraged."""

    new_page_objects_needed: list[str] = Field(default_factory=list)
    """Page objects that need to be created for this test."""
