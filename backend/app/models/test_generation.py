"""Phase 1: Test Case Generation workflow state model.

This state drives the test_generation LangGraph workflow which produces
structured test cases from an ADO ticket, checks for duplicates against
the test registry, and scores automation candidacy before exporting to Excel.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from backend.app.core.constants import WorkflowStatus
from backend.app.models.attachment import AttachmentContext
from backend.app.models.candidacy import AutomationCandidacyResult
from backend.app.models.common import (
    ApprovalDecision,
    KnowledgeItem,
    StrictModel,
    WorkflowError,
)
from backend.app.models.deduplication import DeduplicationResult
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.testcase import TestCase, TestScenario
from backend.app.models.validation import TestCaseValidationResult
from backend.app.tools.azure_devops import WorkItem


class RegistryEntry(StrictModel):
    """A single test method from the test registry, used for dedup comparison."""

    method: str
    title: str
    file_path: str
    domain: str
    markers: list[str] = Field(default_factory=list)
    covers: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    stability: str = "stable"


class TestGenerationState(StrictModel):
    """Workflow state for Phase 1: Test Case Generation.

    Nodes:
      fetch_ticket → retrieve_knowledge → analyze_requirement
      → generate_scenarios → generate_test_cases → review_test_cases
      → dedup_check → automation_candidacy → approval_gate → export_excel
    """

    workflow_id: str
    ticket_id: str
    repository: str
    automation_profile: str
    status: WorkflowStatus = WorkflowStatus.QUEUED

    # Accumulated artifacts
    work_item: WorkItem | None = None
    requirement: Requirement | None = None
    requirement_validation: RequirementValidationResult | None = None
    attachment_context: AttachmentContext | None = None
    retrieved_context: list[KnowledgeItem] = Field(default_factory=list)
    test_registry: list[RegistryEntry] = Field(default_factory=list)
    scenarios: list[TestScenario] = Field(default_factory=list)
    test_cases: list[TestCase] = Field(default_factory=list)
    test_validation: TestCaseValidationResult | None = None

    # Phase 1 specific: deduplication + candidacy
    dedup_results: list[DeduplicationResult] = Field(default_factory=list)
    candidacy_results: list[AutomationCandidacyResult] = Field(default_factory=list)

    # Approval
    approval_status: ApprovalDecision | None = None
    approval_feedback: str | None = None
    gap_approval_status: ApprovalDecision | None = None

    # Output
    excel_path: str | None = None

    # Loop control
    test_generation_attempt: int = Field(default=0, ge=0)

    # Errors
    errors: Annotated[list[WorkflowError], Field(default_factory=list)]
