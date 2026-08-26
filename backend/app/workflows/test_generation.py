"""Phase 1: Test Case Generation workflow.

A 10-node LangGraph that produces structured test cases from an ADO ticket,
checks for duplicates against the test registry, scores automation candidacy,
and exports results to a structured Excel artifact.

Graph:
  START → fetch_ticket → retrieve_knowledge → analyze_requirement
        → generate_scenarios → generate_test_cases → review_test_cases
        → [route: pass/retry/escalate]
        → dedup_check → automation_candidacy → approval_gate
        → [route: approve/revise/reject]
        → export_excel → END
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from inspect import isawaitable
from logging import getLogger
from typing import TYPE_CHECKING, Any, Literal, TypedDict

from langchain_core.runnables import Runnable, RunnableLambda
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from backend.app.agents.automation_candidacy import AutomationCandidacyAgent
from backend.app.agents.deduplication import DeduplicationAgent
from backend.app.agents.qa import (
    IndependentReviewAgent,
    RequirementAgent,
    TestCaseAgent,
    TestScenarioAgent,
)
from backend.app.agents.requirement_validation import RequirementValidationAgent
from backend.app.core.constants import WorkflowStatus
from backend.app.core.exceptions import WorkflowCancelledError
from backend.app.core.observability import (
    bind_workflow_context,
    emit_event,
    reset_workflow_context,
    sanitize_error,
    start_timer,
)
from backend.app.models.candidacy import AutomationCandidacyResult
from backend.app.models.common import ApprovalDecision, KnowledgeItem
from backend.app.models.deduplication import DeduplicationResult
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.test_generation import RegistryEntry, TestGenerationState
from backend.app.models.testcase import TestCase, TestScenario
from backend.app.models.validation import TestCaseValidationResult
from backend.app.services.attachment_context import AttachmentContextService
from backend.app.services.excel_export import ExcelExportService
from backend.app.services.workflow import WorkflowServices
from backend.app.tools.azure_devops import WorkItem

if TYPE_CHECKING:
    from backend.app.models.attachment import AttachmentContext

_log = getLogger(__name__)


class StateUpdate(TypedDict, total=False):
    status: WorkflowStatus
    work_item: WorkItem
    requirement: Requirement
    retrieved_context: list[KnowledgeItem]
    test_registry: list[RegistryEntry]
    scenarios: list[TestScenario]
    test_cases: list[TestCase]
    test_validation: TestCaseValidationResult
    dedup_results: list[DeduplicationResult]
    candidacy_results: list[AutomationCandidacyResult]
    approval_status: ApprovalDecision | None
    approval_feedback: str | None
    gap_approval_status: ApprovalDecision | None
    attachment_context: AttachmentContext | None
    excel_path: str | None
    test_generation_attempt: int
    requirement_validation: RequirementValidationResult


@dataclass(frozen=True, slots=True)
class TestGenerationAgents:
    """Agent bundle for Phase 1 workflow."""

    requirement: RequirementAgent
    scenarios: TestScenarioAgent
    test_cases: TestCaseAgent
    review: IndependentReviewAgent
    deduplication: DeduplicationAgent
    candidacy: AutomationCandidacyAgent
    requirement_validation: RequirementValidationAgent | None = None


@dataclass(frozen=True, slots=True)
class TestGenerationLimits:
    test_generation_attempts: int = 3

    def __post_init__(self) -> None:
        if self.test_generation_attempts < 1:
            raise ValueError("Test generation attempts limit must be positive")


class TestGenerationNodes:
    """Node implementations for Phase 1: Test Case Generation."""

    def __init__(
        self,
        agents: TestGenerationAgents,
        services: WorkflowServices,
        limits: TestGenerationLimits,
        excel_export: ExcelExportService,
        attachment_context_service: AttachmentContextService | None = None,
    ) -> None:
        self._agents = agents
        self._services = services
        self._limits = limits
        self._excel_export = excel_export
        self._attachment_context = attachment_context_service

    # ──────────────────────────────────────────────────────────────────────
    # Nodes
    # ──────────────────────────────────────────────────────────────────────

    async def fetch_ticket(self, state: TestGenerationState) -> StateUpdate:
        if state.work_item is not None:
            return {"work_item": state.work_item, "status": WorkflowStatus.RUNNING}
        work_item = await self._services.fetch_ticket(state.ticket_id)
        return {"work_item": work_item, "status": WorkflowStatus.RUNNING}

    async def retrieve_knowledge(self, state: TestGenerationState) -> StateUpdate:
        """Load product knowledge and test registry for context."""
        work_item = self._require_work_item(state)
        context = await self._services.retrieve_context(
            work_item, state.requirement, state.repository
        )
        # TODO: Load test registry entries from config/knowledge/test_registry/
        # For now, use whatever was pre-loaded in state (or empty).
        return {"retrieved_context": context}

    async def analyze_requirement(self, state: TestGenerationState) -> StateUpdate:
        work_item = self._require_work_item(state)
        requirement = await self._agents.requirement.run(
            workflow_id=state.workflow_id,
            ticket_id=state.ticket_id,
            ticket=work_item.model_dump_json(indent=2),
            context=state.retrieved_context,
            attachment_context=state.attachment_context,
        )
        return {"requirement": requirement}

    async def validate_requirement_alignment(self, state: TestGenerationState) -> StateUpdate:
        """Validate linked code changes against ticket requirements.

        Fetches commit diffs from ADO and judges alignment with acceptance
        criteria. Skips gracefully when no linked git artifacts exist.
        """
        work_item = self._require_work_item(state)
        requirement = self._require_requirement(state)

        if not work_item.linked_git:
            return {}

        if self._agents.requirement_validation is None:
            return {}

        diff_context = await self._services.fetch_commit_diff(
            work_item.linked_git, workflow_id=state.workflow_id
        )

        if not diff_context.changed_files and not diff_context.commit_messages:
            return {}

        result = await self._agents.requirement_validation.run(
            workflow_id=state.workflow_id,
            ticket_id=state.ticket_id,
            work_item=work_item,
            requirement=requirement,
            diff_context=diff_context,
        )
        return {"requirement_validation": result}

    async def extract_attachments(self, state: TestGenerationState) -> StateUpdate:
        """Download and parse work item attachments + Figma designs.

        Extracts text from PDF/Word attachments and fetches Figma design
        context from linked URLs. Skips gracefully when the attachment
        context service is not configured.
        """
        work_item = self._require_work_item(state)

        if self._attachment_context is None:
            return {}

        context = await self._attachment_context.extract_context(work_item)

        # Emit detailed event so the UI can show what was extracted from Figma.
        figma_summary = [
            {
                "file_name": d.file_name,
                "file_key": d.file_key,
                "url": d.url,
                "frames_count": len(d.frames),
                "components_count": len(d.components),
                "text_content_count": len(d.text_content),
                "comments_count": len(d.comments),
                "frame_names": [f.name for f in d.frames],
                "component_names": [c.name for c in d.components],
            }
            for d in context.figma_designs
        ]
        doc_summary = [
            {
                "filename": doc.filename,
                "content_type": doc.content_type,
                "page_count": doc.page_count,
            }
            for doc in context.parsed_documents
        ]
        emit_event(
            "attachment_context.extracted",
            started_at=start_timer(),
            status="success",
            extra={
                "figma_designs": figma_summary,
                "parsed_documents": doc_summary,
                "total_attachments_found": context.total_attachments_found,
                "total_parsed": context.total_parsed,
                "extraction_errors": context.extraction_errors,
            },
        )

        return {"attachment_context": context}

    def gap_review_gate(self, state: TestGenerationState) -> StateUpdate:
        """Human interrupt: review requirement gaps before test generation.

        Presents the requirement validation findings (discrepancies, criteria
        gaps, recommendations) so the reviewer can decide whether to proceed
        with test generation or reject the workflow.

        Decisions:
          - approve: proceed to generate test scenarios/cases
          - reject: cancel the workflow
        """
        validation = state.requirement_validation
        if validation is None:
            # Should not reach here (routing skips this node), but safe fallback
            return {"gap_approval_status": ApprovalDecision.APPROVE}

        raw = interrupt(
            {
                "gate": "gap_review",
                "workflow_id": state.workflow_id,
                "ticket_id": state.ticket_id,
                "summary": validation.summary,
                "aligned": validation.aligned,
                "coverage_ratio": validation.coverage_ratio,
                "discrepancies": [d.model_dump(mode="json") for d in validation.discrepancies],
                "criteria_assessment": [
                    c.model_dump(mode="json") for c in validation.criteria_assessment
                ],
                "recommendations": validation.recommendations,
                "extra_changes_summary": validation.extra_changes_summary,
            }
        )
        decision, _feedback = self._approval_response(raw)
        return {"gap_approval_status": decision}

    def route_after_validation(
        self, state: TestGenerationState
    ) -> Literal["gap_review_gate", "generate_scenarios"]:
        """Route after requirement validation: gate if gaps exist, else skip."""
        if state.requirement_validation is not None:
            return "gap_review_gate"
        return "generate_scenarios"

    def route_gap_review(
        self, state: TestGenerationState
    ) -> Literal["generate_scenarios", "rejected"]:
        """Route after gap review gate: approve → scenarios, reject → end."""
        if state.gap_approval_status is ApprovalDecision.APPROVE:
            return "generate_scenarios"
        return "rejected"

    async def generate_scenarios(self, state: TestGenerationState) -> StateUpdate:
        scenarios = await self._agents.scenarios.run(
            workflow_id=state.workflow_id,
            requirement=self._require_requirement(state),
            context=state.retrieved_context,
        )
        return {"scenarios": scenarios}

    async def generate_test_cases(self, state: TestGenerationState) -> StateUpdate:
        feedback: list[str] = []
        if state.test_validation:
            feedback.extend(state.test_validation.recommendations)
        if state.approval_feedback:
            feedback.append(state.approval_feedback)
        test_cases = await self._agents.test_cases.run(
            workflow_id=state.workflow_id,
            requirement=self._require_requirement(state),
            scenarios=state.scenarios,
            feedback=feedback,
        )
        return {
            "test_cases": test_cases,
            "test_generation_attempt": state.test_generation_attempt + 1,
            "approval_status": None,
            "approval_feedback": None,
        }

    async def review_test_cases(self, state: TestGenerationState) -> StateUpdate:
        result = await self._agents.review.run(
            workflow_id=state.workflow_id,
            requirement=self._require_requirement(state),
            scenarios=state.scenarios,
            test_cases=state.test_cases,
        )
        return {"test_validation": result}

    async def dedup_check(self, state: TestGenerationState) -> StateUpdate:
        """Compare generated test cases against registry."""
        results = await self._agents.deduplication.run(
            workflow_id=state.workflow_id,
            test_cases=state.test_cases,
            registry_entries=state.test_registry,
        )
        return {"dedup_results": results}

    async def automation_candidacy(self, state: TestGenerationState) -> StateUpdate:
        """Score each test case for automation suitability."""
        results = await self._agents.candidacy.run(
            workflow_id=state.workflow_id,
            test_cases=state.test_cases,
            dedup_results=state.dedup_results,
            registry_entries=state.test_registry,
            automation_profile=state.automation_profile,
        )
        return {"candidacy_results": results}

    def approval_gate(self, state: TestGenerationState) -> StateUpdate:
        """Human interrupt: approve, request changes, or reject."""
        raw = interrupt(
            {
                "gate": "test_cases",
                "workflow_id": state.workflow_id,
                "requirement": self._require_requirement(state).model_dump(mode="json"),
                "test_cases": [tc.model_dump(mode="json") for tc in state.test_cases],
                "validation": (
                    state.test_validation.model_dump(mode="json")
                    if state.test_validation
                    else None
                ),
                "dedup_results": [r.model_dump(mode="json") for r in state.dedup_results],
                "candidacy_results": [
                    r.model_dump(mode="json") for r in state.candidacy_results
                ],
            }
        )
        decision, feedback = self._approval_response(raw)
        return {
            "approval_status": decision,
            "approval_feedback": feedback,
            "status": self._approval_status(decision),
        }

    async def export_excel(self, state: TestGenerationState) -> StateUpdate:
        """Generate the Excel artifact as Phase 1 output."""
        work_item = self._require_work_item(state)
        path = self._excel_export.export(
            workflow_id=state.workflow_id,
            ticket_id=state.ticket_id,
            ticket_title=work_item.title,
            repository=state.repository,
            automation_profile=state.automation_profile,
            requirement=self._require_requirement(state),
            scenarios=state.scenarios,
            test_cases=state.test_cases,
            candidacy_results=state.candidacy_results,
            dedup_results=state.dedup_results,
            requirement_validation=state.requirement_validation,
        )
        return {"excel_path": str(path), "status": WorkflowStatus.COMPLETED}

    async def blocked(self, state: TestGenerationState) -> StateUpdate:
        del self, state
        return {"status": WorkflowStatus.BLOCKED}

    async def rejected(self, state: TestGenerationState) -> StateUpdate:
        del self, state
        return {"status": WorkflowStatus.REJECTED}

    # ──────────────────────────────────────────────────────────────────────
    # Routing
    # ──────────────────────────────────────────────────────────────────────

    def route_test_review(
        self, state: TestGenerationState
    ) -> Literal["dedup_check", "generate_test_cases", "blocked"]:
        """Route after review: pass → dedup, retry on failure, escalate with cases."""
        if state.test_validation and state.test_validation.passed:
            return "dedup_check"
        if state.test_generation_attempt < self._limits.test_generation_attempts:
            return "generate_test_cases"
        # Exhausted retries but have cases: escalate to dedup with what we have.
        if state.test_cases:
            return "dedup_check"
        return "blocked"

    def route_approval(
        self, state: TestGenerationState
    ) -> Literal["export_excel", "generate_test_cases", "rejected", "blocked"]:
        """Route after human approval gate."""
        if state.approval_status is ApprovalDecision.APPROVE:
            return "export_excel"
        if state.approval_status is ApprovalDecision.REQUEST_CHANGES:
            if state.test_generation_attempt < self._limits.test_generation_attempts:
                return "generate_test_cases"
            return "blocked"
        return "rejected"

    # ──────────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────────

    @staticmethod
    def _require_work_item(state: TestGenerationState) -> WorkItem:
        if state.work_item is None:
            raise ValueError("Work item missing from workflow state")
        return state.work_item

    @staticmethod
    def _require_requirement(state: TestGenerationState) -> Requirement:
        if state.requirement is None:
            raise ValueError("Requirement missing from workflow state")
        return state.requirement

    @staticmethod
    def _approval_response(raw: object) -> tuple[ApprovalDecision, str | None]:
        if not isinstance(raw, dict):
            raise ValueError("Approval response must be an object")
        decision_value = raw.get("decision")
        if not isinstance(decision_value, str):
            raise ValueError("Approval decision must be a string")
        feedback_value = raw.get("feedback")
        return (
            ApprovalDecision(decision_value),
            str(feedback_value) if feedback_value is not None else None,
        )

    @staticmethod
    def _approval_status(decision: ApprovalDecision) -> WorkflowStatus:
        if decision is ApprovalDecision.APPROVE:
            return WorkflowStatus.APPROVED
        if decision is ApprovalDecision.REQUEST_CHANGES:
            return WorkflowStatus.RUNNING
        return WorkflowStatus.REJECTED


# ──────────────────────────────────────────────────────────────────────────────
# Observed node wrapper (reuses pattern from qa.py)
# ──────────────────────────────────────────────────────────────────────────────

CancellationCheck = Callable[[str], Awaitable[None]]
ProgressCallback = Callable[[str, str], Awaitable[None]]
NodeCallable = Callable[[TestGenerationState], StateUpdate | Awaitable[StateUpdate]]


def _observed_node(
    name: str,
    function: NodeCallable,
    *,
    cancellation_check: CancellationCheck | None = None,
    progress_callback: ProgressCallback | None = None,
) -> Runnable[TestGenerationState, Any]:
    """Wraps a node function with observability, cancellation, and progress reporting."""

    async def invoke(state: TestGenerationState) -> StateUpdate:
        started_at = start_timer()
        token = bind_workflow_context(
            workflow_id=state.workflow_id, ticket_id=state.ticket_id, node=name
        )
        try:
            if cancellation_check is not None:
                await cancellation_check(state.workflow_id)
            if progress_callback is not None:
                await progress_callback(state.workflow_id, name)
            value = function(state)
            result = await value if isawaitable(value) else value
        except WorkflowCancelledError as exc:
            emit_event(
                "workflow.node.completed",
                started_at=started_at,
                status="cancelled",
                error=sanitize_error(exc),
            )
            raise
        except GraphInterrupt:
            emit_event("workflow.node.completed", started_at=started_at, status="interrupted")
            raise
        except Exception as exc:
            _log.error(
                "Node %s failed for workflow %s: %s",
                name,
                state.workflow_id,
                exc,
                exc_info=True,
            )
            emit_event(
                "workflow.node.completed",
                started_at=started_at,
                status="error",
                error=sanitize_error(exc),
            )
            raise
        else:
            emit_event("workflow.node.completed", started_at=started_at, status="success")
            return result
        finally:
            reset_workflow_context(token)

    return RunnableLambda(invoke)


# ──────────────────────────────────────────────────────────────────────────────
# Graph builder
# ──────────────────────────────────────────────────────────────────────────────


def build_test_generation_workflow(
    *,
    agents: TestGenerationAgents,
    services: WorkflowServices,
    excel_export: ExcelExportService,
    attachment_context_service: AttachmentContextService | None = None,
    limits: TestGenerationLimits | None = None,
    checkpointer: BaseCheckpointSaver[str] | None = None,
    cancellation_check: CancellationCheck | None = None,
    progress_callback: ProgressCallback | None = None,
) -> CompiledStateGraph:  # type: ignore[type-arg]
    """Build and compile the Phase 1: Test Case Generation workflow graph."""
    nodes = TestGenerationNodes(
        agents,
        services,
        limits or TestGenerationLimits(),
        excel_export,
        attachment_context_service=attachment_context_service,
    )

    def observe(name: str, function: NodeCallable) -> Runnable[TestGenerationState, Any]:
        return _observed_node(
            name,
            function,
            cancellation_check=cancellation_check,
            progress_callback=progress_callback,
        )

    graph = StateGraph(TestGenerationState)

    # Register nodes
    graph.add_node("fetch_ticket", observe("fetch_ticket", nodes.fetch_ticket))
    graph.add_node(
        "extract_attachments", observe("extract_attachments", nodes.extract_attachments)
    )
    graph.add_node("retrieve_knowledge", observe("retrieve_knowledge", nodes.retrieve_knowledge))
    graph.add_node(
        "analyze_requirement", observe("analyze_requirement", nodes.analyze_requirement)
    )
    graph.add_node(
        "validate_requirement_alignment",
        observe("validate_requirement_alignment", nodes.validate_requirement_alignment),
    )
    graph.add_node("gap_review_gate", observe("gap_review_gate", nodes.gap_review_gate))
    graph.add_node("generate_scenarios", observe("generate_scenarios", nodes.generate_scenarios))
    graph.add_node(
        "generate_test_cases", observe("generate_test_cases", nodes.generate_test_cases)
    )
    graph.add_node("review_test_cases", observe("review_test_cases", nodes.review_test_cases))
    graph.add_node("dedup_check", observe("dedup_check", nodes.dedup_check))
    graph.add_node(
        "automation_candidacy", observe("automation_candidacy", nodes.automation_candidacy)
    )
    graph.add_node("approval_gate", observe("approval_gate", nodes.approval_gate))
    graph.add_node("export_excel", observe("export_excel", nodes.export_excel))
    graph.add_node("blocked", observe("blocked", nodes.blocked))
    graph.add_node("rejected", observe("rejected", nodes.rejected))

    # Edges
    graph.add_edge(START, "fetch_ticket")
    graph.add_edge("fetch_ticket", "extract_attachments")
    graph.add_edge("extract_attachments", "retrieve_knowledge")
    graph.add_edge("retrieve_knowledge", "analyze_requirement")
    graph.add_edge("analyze_requirement", "validate_requirement_alignment")
    graph.add_conditional_edges(
        "validate_requirement_alignment", nodes.route_after_validation
    )
    graph.add_conditional_edges("gap_review_gate", nodes.route_gap_review)
    graph.add_edge("generate_scenarios", "generate_test_cases")
    graph.add_edge("generate_test_cases", "review_test_cases")
    graph.add_conditional_edges("review_test_cases", nodes.route_test_review)
    graph.add_edge("dedup_check", "automation_candidacy")
    graph.add_edge("automation_candidacy", "approval_gate")
    graph.add_conditional_edges("approval_gate", nodes.route_approval)
    graph.add_edge("export_excel", END)
    graph.add_edge("blocked", END)
    graph.add_edge("rejected", END)

    return graph.compile(checkpointer=checkpointer)
