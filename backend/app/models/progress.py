"""Structured workflow progress model for UI rendering.

This module provides a typed representation of each workflow step's outcome,
enabling the UI to render a timeline like:

    QA Agent Run #1024
    +  Requirement extracted
    +  14 scenarios generated
    +  Test case review passed
    +  Automation plan generated
    !  Code generated (attempt 2/3)
    +  42 tests executed, 42 passed
    READY FOR PR

The progress is derived from QAWorkflowState at read time (no extra persistence).
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field

from backend.app.models.common import StrictModel


class StepStatus(StrEnum):
    """Status of an individual workflow step."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    WAITING_APPROVAL = "waiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"


class StepKind(StrEnum):
    """Classifies a step for UI rendering (icon, color, interaction)."""

    AGENT = "agent"
    REVIEW = "review"
    HUMAN_GATE = "human_gate"
    VALIDATION = "validation"
    EXECUTION = "execution"
    GIT = "git"


class StepMetrics(StrictModel):
    """Quantitative outcomes for a step (all optional, varies by step type)."""

    count: int | None = None
    passed: int | None = None
    failed: int | None = None
    skipped: int | None = None
    attempt: int | None = None
    max_attempts: int | None = None
    duration_seconds: float | None = None


class WorkflowStep(StrictModel):
    """A single step in the workflow progress timeline."""

    key: str = Field(description="Stable machine identifier for this step.")
    label: str = Field(description="Human-readable step name for UI display.")
    kind: StepKind
    status: StepStatus = StepStatus.PENDING
    summary: str | None = Field(
        default=None,
        description="Short human-readable outcome, e.g. '14 scenarios generated'.",
    )
    metrics: StepMetrics | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class WorkflowProgress(StrictModel):
    """Full progress timeline for a QA workflow run.

    Derived from QAWorkflowState; no separate persistence required.
    The UI renders this as an ordered list of steps with visual indicators.
    """

    workflow_id: str
    ticket_id: str
    overall_status: str = Field(description="Top-level workflow status from WorkflowStatus enum.")
    steps: list[WorkflowStep] = Field(default_factory=list)
    current_step: str | None = Field(
        default=None,
        description="Key of the currently active step (running or awaiting approval).",
    )
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
