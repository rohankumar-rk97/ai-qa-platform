"""Models for Requirement vs Code Change Validation.

Given a ticket's requirements/acceptance criteria and the actual code diff
from linked commits, the requirement validation agent judges whether the
changes align with the request, flags extra/unrelated changes, and
identifies acceptance criteria that are not fully addressed.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from backend.app.models.common import Severity, StrictModel


class DiscrepancyKind(StrEnum):
    """Classification of a code-vs-requirement mismatch."""

    EXTRA_CHANGE = "extra_change"
    """Code change not traceable to any stated requirement."""

    SCOPE_CREEP = "scope_creep"
    """Change touches areas beyond what the ticket describes."""

    CONTRADICTS_REQUIREMENT = "contradicts_requirement"
    """Code behaviour conflicts with a stated requirement."""

    MISSING_IMPLEMENTATION = "missing_implementation"
    """A requirement is referenced but not implemented in the diff."""


class CriteriaStatus(StrEnum):
    """Fulfilment status for a single acceptance criterion."""

    FULLY_MET = "fully_met"
    PARTIALLY_MET = "partially_met"
    NOT_MET = "not_met"
    CANNOT_DETERMINE = "cannot_determine"


class CodeChangeDiscrepancy(StrictModel):
    """One mismatch between code changes and ticket requirements."""

    kind: DiscrepancyKind
    """Classification of the discrepancy."""

    severity: Severity = Severity.WARNING
    """How critical this mismatch is."""

    file_path: str
    """Repository-relative path of the file exhibiting the discrepancy."""

    description: str
    """Human-readable explanation of the mismatch."""

    related_requirement: str | None = None
    """Which requirement or criterion this relates to, if identifiable."""


class AcceptanceCriteriaGap(StrictModel):
    """Assessment of a single acceptance criterion against the code diff."""

    criterion: str
    """The acceptance criterion text from the ticket."""

    status: CriteriaStatus
    """Whether the criterion is addressed by the code changes."""

    evidence: str = ""
    """Brief reference to the file/function that addresses (or should address) this criterion."""

    gap_description: str = ""
    """When not fully met, what is missing or incomplete."""


class RequirementValidationResult(StrictModel):
    """Complete result of validating code changes against ticket requirements."""

    aligned: bool
    """Overall judgement: True when changes are consistent with the requirement
    and all acceptance criteria are at least partially met with no critical
    discrepancies."""

    summary: str
    """One-paragraph narrative summarising the validation outcome."""

    discrepancies: list[CodeChangeDiscrepancy] = Field(default_factory=list)
    """All detected mismatches between the diff and stated requirements."""

    criteria_assessment: list[AcceptanceCriteriaGap] = Field(default_factory=list)
    """Per-criterion fulfilment assessment."""

    extra_changes_summary: str = ""
    """Summarises code changes that do not map to any requirement."""

    coverage_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    """Fraction of acceptance criteria that are fully or partially met."""

    recommendations: list[str] = Field(default_factory=list)
    """Suggested actions to close gaps or resolve discrepancies."""
