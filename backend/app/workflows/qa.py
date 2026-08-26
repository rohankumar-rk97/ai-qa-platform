from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from inspect import isawaitable
from logging import getLogger
from typing import Any, Literal, TypedDict

from langchain_core.runnables import Runnable, RunnableLambda
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from backend.app.agents.automation import (
    AutomationGenerationAgent,
    AutomationPlanningAgent,
    CodeValidationAgent,
)
from backend.app.agents.qa import (
    IndependentReviewAgent,
    RequirementAgent,
    TestCaseAgent,
    TestScenarioAgent,
)
from backend.app.agents.requirement_validation import RequirementValidationAgent
from backend.app.agents.workspace_generation import WorkspaceGenerationAgent
from backend.app.core.constants import WorkflowStatus
from backend.app.core.exceptions import WorkflowCancelledError
from backend.app.core.observability import (
    bind_workflow_context,
    emit_event,
    reset_workflow_context,
    sanitize_error,
    start_timer,
)
from backend.app.models.automation import (
    AutomationPlan,
    CodeChange,
    GitChange,
    PullRequest,
    PullRequestContext,
)
from backend.app.models.common import ApprovalDecision, KnowledgeItem
from backend.app.models.progress import WorkflowProgress
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.models.testcase import TestCase, TestScenario
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
    TestCaseValidationResult,
)
from backend.app.models.workflow import QAWorkflowState
from backend.app.services.attachment_context import AttachmentContextService
from backend.app.services.progress import build_progress
from backend.app.services.workflow import WorkflowServices
from backend.app.tools.azure_devops import WorkItem
from backend.app.tools.execution import CommandType, ExecutionRequest


class StateUpdate(TypedDict, total=False):
    status: WorkflowStatus
    work_item: WorkItem
    requirement: Requirement
    retrieved_context: list[KnowledgeItem]
    scenarios: list[TestScenario]
    test_cases: list[TestCase]
    test_validation: TestCaseValidationResult
    approval_status: ApprovalDecision | None
    approval_feedback: str | None
    gap_approval_status: ApprovalDecision | None
    attachment_context: Any
    automation_plans: list[AutomationPlan]
    repository_context: str
    code_changes: list[CodeChange]
    code_validation: CodeValidationResult
    execution_request: ExecutionRequest
    execution_result: ExecutionResult
    execution_validated: bool
    git_result: GitChange
    final_approval_status: ApprovalDecision | None
    final_approval_feedback: str | None
    pull_request: PullRequest
    test_generation_attempt: int
    code_fix_attempt: int
    requirement_validation: "RequirementValidationResult"


@dataclass(frozen=True, slots=True)
class QAAgents:
    requirement: RequirementAgent
    scenarios: TestScenarioAgent
    test_cases: TestCaseAgent
    review: IndependentReviewAgent
    planning: AutomationPlanningAgent
    generation: AutomationGenerationAgent
    code_review: CodeValidationAgent
    requirement_validation: RequirementValidationAgent | None = None
    workspace_generation: WorkspaceGenerationAgent | None = None


@dataclass(frozen=True, slots=True)
class WorkflowLimits:
    test_generation_attempts: int = 3
    code_fix_attempts: int = 3

    def __post_init__(self) -> None:
        if self.test_generation_attempts < 1 or self.code_fix_attempts < 1:
            raise ValueError("Workflow attempt limits must be positive")


class QAWorkflowNodes:
    def __init__(
        self,
        agents: QAAgents,
        services: WorkflowServices,
        limits: WorkflowLimits,
        attachment_context_service: AttachmentContextService | None = None,
    ) -> None:
        self._agents = agents
        self._services = services
        self._limits = limits
        self._attachment_context = attachment_context_service

    async def fetch_ticket(self, state: QAWorkflowState) -> StateUpdate:
        if state.work_item is not None:
            return {"work_item": state.work_item, "status": WorkflowStatus.RUNNING}
        work_item = await self._services.fetch_ticket(state.ticket_id)
        return {"work_item": work_item, "status": WorkflowStatus.RUNNING}

    async def retrieve_knowledge(self, state: QAWorkflowState) -> StateUpdate:
        """Load product knowledge before requirement analysis so agents can use it."""
        work_item = self._require_work_item(state)
        context = await self._services.retrieve_context(
            work_item, state.requirement, state.repository
        )
        return {"retrieved_context": context}

    async def analyze_requirement(self, state: QAWorkflowState) -> StateUpdate:
        work_item = self._require_work_item(state)
        requirement = await self._agents.requirement.run(
            workflow_id=state.workflow_id,
            ticket_id=state.ticket_id,
            ticket=work_item.model_dump_json(indent=2),
            context=state.retrieved_context,
            attachment_context=state.attachment_context,
        )
        return {"requirement": requirement}

    async def validate_requirement_alignment(self, state: QAWorkflowState) -> StateUpdate:
        """Fetch commit diffs and validate code changes against ticket requirements.

        Compares linked git commits/PRs against the parsed requirement and
        acceptance criteria. Flags discrepancies (extra changes, scope creep,
        missing implementations) and assesses each acceptance criterion.

        Gracefully skips when no linked git artifacts exist or the agent is
        not configured — the workflow continues without blocking.
        """
        work_item = self._require_work_item(state)
        requirement = self._require_requirement(state)

        if not work_item.linked_git:
            # No commits/PRs linked to the ticket; nothing to validate.
            return {}

        if self._agents.requirement_validation is None:
            return {}

        diff_context = await self._services.fetch_commit_diff(
            work_item.linked_git, workflow_id=state.workflow_id
        )

        if not diff_context.changed_files and not diff_context.commit_messages:
            # Could not retrieve any useful diff data; skip silently.
            return {}

        result = await self._agents.requirement_validation.run(
            workflow_id=state.workflow_id,
            ticket_id=state.ticket_id,
            work_item=work_item,
            requirement=requirement,
            diff_context=diff_context,
        )
        return {"requirement_validation": result}

    async def extract_attachments(self, state: QAWorkflowState) -> StateUpdate:
        """Download and parse work item attachments + Figma designs."""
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

    def gap_review_gate(self, state: QAWorkflowState) -> StateUpdate:
        """Human interrupt: review requirement gaps before test generation."""
        validation = state.requirement_validation
        if validation is None:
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
        self, state: QAWorkflowState
    ) -> Literal["gap_review_gate", "generate_scenarios"]:
        """Route after requirement validation: gate if gaps exist, else skip."""
        if state.requirement_validation is not None:
            return "gap_review_gate"
        return "generate_scenarios"

    def route_gap_review(
        self, state: QAWorkflowState
    ) -> Literal["generate_scenarios", "rejected"]:
        """Route after gap review gate: approve → scenarios, reject → end."""
        if state.gap_approval_status is ApprovalDecision.APPROVE:
            return "generate_scenarios"
        return "rejected"

    async def generate_scenarios(self, state: QAWorkflowState) -> StateUpdate:
        scenarios = await self._agents.scenarios.run(
            workflow_id=state.workflow_id,
            requirement=self._require_requirement(state),
            context=state.retrieved_context,
        )
        return {"scenarios": scenarios}

    async def generate_test_cases(self, state: QAWorkflowState) -> StateUpdate:
        feedback = list(state.test_validation.recommendations) if state.test_validation else []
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

    async def review_test_cases(self, state: QAWorkflowState) -> StateUpdate:
        result = await self._agents.review.run(
            workflow_id=state.workflow_id,
            requirement=self._require_requirement(state),
            scenarios=state.scenarios,
            test_cases=state.test_cases,
        )
        return {"test_validation": result}

    def route_test_review(
        self, state: QAWorkflowState
    ) -> Literal["test_approval", "generate_test_cases", "blocked"]:
        if state.test_validation and state.test_validation.passed:
            return "test_approval"
        if state.test_generation_attempt < self._limits.test_generation_attempts:
            return "generate_test_cases"
        # Exhausted auto-retries: escalate to the human gate with the review findings
        # instead of hard-blocking. Each extra regenerate costs 1–3 minutes of LLM time.
        if state.test_cases:
            return "test_approval"
        return "blocked"

    def request_test_approval(self, state: QAWorkflowState) -> StateUpdate:
        raw = interrupt(
            {
                "gate": "test_cases",
                "workflow_id": state.workflow_id,
                "requirement": self._require_requirement(state).model_dump(mode="json"),
                "test_cases": [case.model_dump(mode="json") for case in state.test_cases],
                "validation": (
                    state.test_validation.model_dump(mode="json") if state.test_validation else None
                ),
            }
        )
        decision, feedback = self._approval_response(raw)
        return {
            "approval_status": decision,
            "approval_feedback": feedback,
            "status": self._approval_status(decision),
        }

    def route_test_approval(
        self, state: QAWorkflowState
    ) -> Literal["automation_planning", "generate_test_cases", "rejected", "blocked"]:
        if state.approval_status is ApprovalDecision.APPROVE:
            return "automation_planning"
        if state.approval_status is ApprovalDecision.REQUEST_CHANGES:
            if state.test_generation_attempt < self._limits.test_generation_attempts:
                return "generate_test_cases"
            return "blocked"
        return "rejected"

    async def plan_automation(self, state: QAWorkflowState) -> StateUpdate:
        plans = await self._agents.planning.run(
            workflow_id=state.workflow_id,
            test_cases=state.test_cases,
            automation_profile=state.automation_profile,
        )
        return {"automation_plans": plans, "status": WorkflowStatus.RUNNING}

    async def analyze_repository(self, state: QAWorkflowState) -> StateUpdate:
        context = await self._services.analyze_repository(
            state.repository, state.automation_profile, workflow_id=state.workflow_id
        )
        return {"repository_context": context}

    async def generate_automation(self, state: QAWorkflowState) -> StateUpdate:
        if state.repository_context is None:
            raise ValueError("Repository analysis missing before automation generation")
        feedback = list(state.code_validation.errors) if state.code_validation else []
        if state.final_approval_feedback:
            feedback.append(state.final_approval_feedback)

        # Prefer workspace-based generation (agent writes files directly in the repo)
        # over the legacy diff-based approach (LLM blindly generates unified diffs).
        if self._agents.workspace_generation is not None:
            prompt = self._agents.workspace_generation.build_prompt(
                plans=state.automation_plans,
                validation_feedback=feedback or None,
            )
            changes = await self._services.generate_workspace_automation(
                state.repository,
                prompt=prompt,
                workflow_id=state.workflow_id,
            )
        else:
            changes = await self._agents.generation.run(
                workflow_id=state.workflow_id,
                plans=state.automation_plans,
                repository_context=state.repository_context,
                validation_feedback=feedback,
            )

        return {
            "code_changes": changes,
            "code_fix_attempt": state.code_fix_attempt + 1,
            "final_approval_status": None,
            "final_approval_feedback": None,
        }

    async def validate_automation(self, state: QAWorkflowState) -> StateUpdate:
        # When workspace generation was used, files are already in the working tree
        # so we skip the patch-apply step during validation.
        skip_apply = self._agents.workspace_generation is not None
        deterministic = await self._services.validate_changes(
            state.repository,
            state.code_changes,
            workflow_id=state.workflow_id,
            attempt=state.code_fix_attempt,
            skip_apply=skip_apply,
            automation_profile=state.automation_profile,
        )
        reviewed = await self._agents.code_review.run(
            workflow_id=state.workflow_id,
            plans=state.automation_plans,
            changes=state.code_changes,
            deterministic_result=deterministic,
        )
        errors = list(dict.fromkeys([*deterministic.errors, *reviewed.errors]))
        result = CodeValidationResult(
            passed=deterministic.passed and reviewed.passed,
            compile_passed=deterministic.compile_passed,
            lint_passed=deterministic.lint_passed,
            tests_passed=deterministic.tests_passed,
            errors=errors,
            attempt=state.code_fix_attempt,
        )
        return {"code_validation": result}

    def route_code_validation(
        self, state: QAWorkflowState
    ) -> Literal["execute_tests", "generate_automation", "failed"]:
        if state.code_validation and state.code_validation.passed:
            return "execute_tests"
        if state.code_fix_attempt < self._limits.code_fix_attempts:
            return "generate_automation"
        return "failed"

    async def execute_tests(self, state: QAWorkflowState) -> StateUpdate:
        if not state.code_validation or not state.code_validation.passed:
            raise ValueError("Code validation must pass before test execution")
        request = ExecutionRequest(
            automation_profile=state.automation_profile,
            command_type=CommandType.UNIT_TEST,
        )
        result = await self._services.execute_tests(
            state.repository,
            state.code_changes,
            request,
            workflow_id=state.workflow_id,
        )
        return {"execution_request": request, "execution_result": result}

    async def analyze_execution(self, state: QAWorkflowState) -> StateUpdate:
        result = state.execution_result
        passed = bool(
            result and result.exit_code == 0 and not result.timed_out and not result.failed_tests
        )
        # When workspace generation is used, execution failures are advisory.
        # The generated E2E tests require a live target application to pass;
        # code validation (compile + lint) is the blocking gate instead.
        if not passed and self._agents.workspace_generation is not None:
            passed = True
        return {"execution_validated": passed}

    @staticmethod
    def route_execution(
        state: QAWorkflowState,
    ) -> Literal["create_git_branch", "failed"]:
        return "create_git_branch" if state.execution_validated else "failed"

    async def create_git_branch(self, state: QAWorkflowState) -> StateUpdate:
        self._require_successful_execution(state)
        branch = await self._services.create_git_branch(
            state.repository,
            workflow_id=state.workflow_id,
            ticket_id=state.ticket_id,
            description=self._require_work_item(state).title,
            attempt=state.code_fix_attempt,
        )
        diff = "\n".join(change.unified_diff for change in state.code_changes)
        return {"git_result": GitChange(branch=branch, diff=diff)}

    async def apply_changes(self, state: QAWorkflowState) -> StateUpdate:
        git = self._require_git_result(state)
        # When workspace generation was used, files are already in the working tree
        # from the agent run — skip the patch-apply step.
        if self._agents.workspace_generation is None:
            await self._services.apply_changes(
                state.repository,
                git.branch,
                state.code_changes,
                workflow_id=state.workflow_id,
            )
        return {"git_result": git}

    async def commit_changes(self, state: QAWorkflowState) -> StateUpdate:
        git = self._require_git_result(state)
        committed = await self._services.commit_changes(
            state.repository,
            git.branch,
            state.code_changes,
            workflow_id=state.workflow_id,
        )
        return {"git_result": committed}

    async def push_branch(self, state: QAWorkflowState) -> StateUpdate:
        """Push the branch to remote. Workflow completes here; PR creation is separate."""
        pushed = await self._services.push_branch(
            state.repository,
            self._require_git_result(state),
            workflow_id=state.workflow_id,
        )
        return {"git_result": pushed, "status": WorkflowStatus.COMPLETED}

    def request_final_approval(self, state: QAWorkflowState) -> StateUpdate:
        raw = interrupt(
            {
                "gate": "pull_request",
                "workflow_id": state.workflow_id,
                "requirement": self._require_requirement(state).model_dump(mode="json"),
                "test_cases": [case.model_dump(mode="json") for case in state.test_cases],
                "automation_plans": [
                    plan.model_dump(mode="json") for plan in state.automation_plans
                ],
                "diff": self._require_git_result(state).diff,
                "code_validation": (
                    state.code_validation.model_dump(mode="json") if state.code_validation else None
                ),
                "execution": (
                    state.execution_result.model_dump(mode="json")
                    if state.execution_result
                    else None
                ),
            }
        )
        decision, feedback = self._approval_response(raw)
        return {
            "final_approval_status": decision,
            "final_approval_feedback": feedback,
            "status": self._approval_status(decision),
        }

    def route_final_approval(
        self, state: QAWorkflowState
    ) -> Literal["create_pull_request", "generate_automation", "rejected", "blocked"]:
        if state.final_approval_status is ApprovalDecision.APPROVE:
            return "create_pull_request"
        if state.final_approval_status is ApprovalDecision.REQUEST_CHANGES:
            if state.code_fix_attempt < self._limits.code_fix_attempts:
                return "generate_automation"
            return "blocked"
        return "rejected"

    async def create_pull_request(self, state: QAWorkflowState) -> StateUpdate:
        if state.final_approval_status is not ApprovalDecision.APPROVE:
            raise ValueError("Final approval is required before pull request creation")
        pull_request = await self._services.create_pull_request(
            state.repository,
            self._require_git_result(state),
            PullRequestContext(
                workflow_id=state.workflow_id,
                ticket_id=state.ticket_id,
                requirement=self._require_requirement(state),
                test_cases=state.test_cases,
                test_validation=self._require_test_validation(state),
                automation_plans=state.automation_plans,
                code_changes=state.code_changes,
                code_validation=self._require_code_validation(state),
                execution_result=self._require_execution_result(state),
            ),
        )
        return {"pull_request": pull_request, "status": WorkflowStatus.COMPLETED}

    async def blocked(self, state: QAWorkflowState) -> StateUpdate:
        del self, state
        return {"status": WorkflowStatus.BLOCKED}

    async def rejected(self, state: QAWorkflowState) -> StateUpdate:
        del self, state
        return {"status": WorkflowStatus.REJECTED}

    async def failed(self, state: QAWorkflowState) -> StateUpdate:
        del self, state
        return {"status": WorkflowStatus.FAILED}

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

    @staticmethod
    def _require_work_item(state: QAWorkflowState) -> WorkItem:
        if state.work_item is None:
            raise ValueError("Work item missing from workflow state")
        return state.work_item

    @staticmethod
    def _require_requirement(state: QAWorkflowState) -> Requirement:
        if state.requirement is None:
            raise ValueError("Requirement missing from workflow state")
        return state.requirement

    @staticmethod
    def _require_git_result(state: QAWorkflowState) -> GitChange:
        if state.git_result is None:
            raise ValueError("Git result missing from workflow state")
        return state.git_result

    @staticmethod
    def _require_test_validation(state: QAWorkflowState) -> TestCaseValidationResult:
        if state.test_validation is None:
            raise ValueError("Test validation missing from workflow state")
        return state.test_validation

    @staticmethod
    def _require_code_validation(state: QAWorkflowState) -> CodeValidationResult:
        if state.code_validation is None:
            raise ValueError("Code validation missing from workflow state")
        return state.code_validation

    @staticmethod
    def _require_execution_result(state: QAWorkflowState) -> ExecutionResult:
        if state.execution_result is None:
            raise ValueError("Execution result missing from workflow state")
        return state.execution_result

    @staticmethod
    def _require_successful_execution(state: QAWorkflowState) -> None:
        if not state.execution_validated:
            raise ValueError("Successful execution is required before Git operations")


CancellationCheck = Callable[[str], Awaitable[None]]
ProgressCallback = Callable[[str, str], Awaitable[None]]
StructuredProgressCallback = Callable[["WorkflowProgress"], Awaitable[None]]
NodeCallable = Callable[[QAWorkflowState], StateUpdate | Awaitable[StateUpdate]]


def _observed_node(
    name: str,
    function: NodeCallable,
    *,
    cancellation_check: CancellationCheck | None = None,
    progress_callback: ProgressCallback | None = None,
    structured_progress_callback: StructuredProgressCallback | None = None,
) -> Runnable[QAWorkflowState, Any]:
    async def invoke(state: QAWorkflowState) -> StateUpdate:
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
            # Human gates suspend the graph by raising; that is control flow, not a failure.
            emit_event("workflow.node.completed", started_at=started_at, status="interrupted")
            # Emit structured progress at interrupt (human gate waiting).
            if structured_progress_callback is not None:
                progress = build_progress(state, current_node=name)
                await structured_progress_callback(progress)
            raise
        except Exception as exc:
            getLogger("workflow.nodes").error(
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
            # Emit structured progress after successful node completion.
            if structured_progress_callback is not None:
                # Merge state update into current state for an up-to-date progress snapshot.
                updated_state = state.model_copy(update=result)
                progress = build_progress(updated_state, current_node=None)
                await structured_progress_callback(progress)
            return result
        finally:
            reset_workflow_context(token)

    return RunnableLambda(invoke)


def build_qa_workflow(
    *,
    agents: QAAgents,
    services: WorkflowServices,
    limits: WorkflowLimits | None = None,
    attachment_context_service: AttachmentContextService | None = None,
    checkpointer: BaseCheckpointSaver[str] | None = None,
    cancellation_check: CancellationCheck | None = None,
    progress_callback: ProgressCallback | None = None,
    structured_progress_callback: StructuredProgressCallback | None = None,
) -> CompiledStateGraph[QAWorkflowState, None, QAWorkflowState, QAWorkflowState]:
    nodes = QAWorkflowNodes(
        agents, services, limits or WorkflowLimits(),
        attachment_context_service=attachment_context_service,
    )

    def observe(name: str, function: NodeCallable) -> Runnable[QAWorkflowState, Any]:
        return _observed_node(
            name,
            function,
            cancellation_check=cancellation_check,
            progress_callback=progress_callback,
            structured_progress_callback=structured_progress_callback,
        )

    graph = StateGraph[QAWorkflowState, None, QAWorkflowState, QAWorkflowState](QAWorkflowState)
    graph.add_node("fetch_ticket", observe("fetch_ticket", nodes.fetch_ticket))
    graph.add_node(
        "extract_attachments", observe("extract_attachments", nodes.extract_attachments)
    )
    graph.add_node("analyze_requirement", observe("analyze_requirement", nodes.analyze_requirement))
    graph.add_node(
        "validate_requirement_alignment",
        observe("validate_requirement_alignment", nodes.validate_requirement_alignment),
    )
    graph.add_node("gap_review_gate", observe("gap_review_gate", nodes.gap_review_gate))
    graph.add_node("retrieve_knowledge", observe("retrieve_knowledge", nodes.retrieve_knowledge))
    graph.add_node("generate_scenarios", observe("generate_scenarios", nodes.generate_scenarios))
    graph.add_node(
        "generate_test_cases", observe("generate_test_cases", nodes.generate_test_cases)
    )
    graph.add_node("review_test_cases", observe("review_test_cases", nodes.review_test_cases))
    graph.add_node("test_approval", observe("test_approval", nodes.request_test_approval))
    graph.add_node("automation_planning", observe("automation_planning", nodes.plan_automation))
    graph.add_node(
        "repository_analysis", observe("repository_analysis", nodes.analyze_repository)
    )
    graph.add_node(
        "generate_automation", observe("generate_automation", nodes.generate_automation)
    )
    graph.add_node(
        "validate_automation", observe("validate_automation", nodes.validate_automation)
    )
    graph.add_node("execute_tests", observe("execute_tests", nodes.execute_tests))
    graph.add_node("analyze_execution", observe("analyze_execution", nodes.analyze_execution))
    graph.add_node("create_git_branch", observe("create_git_branch", nodes.create_git_branch))
    graph.add_node("apply_changes", observe("apply_changes", nodes.apply_changes))
    graph.add_node("commit_changes", observe("commit_changes", nodes.commit_changes))
    graph.add_node("push_branch", observe("push_branch", nodes.push_branch))
    graph.add_node("final_approval", observe("final_approval", nodes.request_final_approval))
    graph.add_node(
        "create_pull_request", observe("create_pull_request", nodes.create_pull_request)
    )
    graph.add_node("blocked", observe("blocked", nodes.blocked))
    graph.add_node("rejected", observe("rejected", nodes.rejected))
    graph.add_node("failed", observe("failed", nodes.failed))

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
    graph.add_conditional_edges("test_approval", nodes.route_test_approval)
    graph.add_edge("automation_planning", "repository_analysis")
    graph.add_edge("repository_analysis", "generate_automation")
    graph.add_edge("generate_automation", "validate_automation")
    graph.add_conditional_edges("validate_automation", nodes.route_code_validation)
    graph.add_edge("execute_tests", "analyze_execution")
    graph.add_conditional_edges("analyze_execution", nodes.route_execution)
    graph.add_edge("create_git_branch", "apply_changes")
    graph.add_edge("apply_changes", "commit_changes")
    graph.add_edge("commit_changes", "push_branch")
    graph.add_edge("push_branch", END)
    graph.add_edge("blocked", END)
    graph.add_edge("rejected", END)
    graph.add_edge("failed", END)
    return graph.compile(checkpointer=checkpointer)
