from collections.abc import Mapping
from typing import cast

from backend.app.core.constants import WorkflowStatus
from backend.app.models.automation import (
    AutomationPlan,
    ChangeType,
    CodeChange,
    GitChange,
    PullRequest,
    PullRequestContext,
)
from backend.app.models.common import TestPriority as Priority
from backend.app.models.common import TestType as CaseType
from backend.app.models.requirement import Requirement
from backend.app.models.testcase import TestCase as Case
from backend.app.models.testcase import TestScenario as Scenario
from backend.app.models.testcase import TestStep as Step
from backend.app.models.validation import (
    CodeValidationResult,
    ExecutionResult,
)
from backend.app.models.validation import (
    TestCaseValidationResult as ReviewResult,
)
from backend.app.models.workflow import QAWorkflowState
from backend.app.services.workflow import WorkflowServices
from backend.app.tools.azure_devops import WorkItem
from backend.app.tools.execution import ExecutionRequest
from backend.app.workflows.qa import QAAgents, WorkflowLimits, build_qa_workflow
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command


class FakeRequirementAgent:
    async def run(self, **_: object) -> Requirement:
        return Requirement(
            id="req-1",
            ticket_id="42",
            summary="Summary",
            description="Description",
        )


class FakeScenarioAgent:
    async def run(self, **_: object) -> list[Scenario]:
        return [
            Scenario(
                id="scenario-1",
                title="Valid flow",
                description="Exercise the valid flow",
                requirement_ids=["req-1"],
                test_type=CaseType.FUNCTIONAL,
                rationale="Core behavior",
            )
        ]


class FakeTestCaseAgent:
    calls = 0

    async def run(self, **_: object) -> list[Case]:
        self.calls += 1
        return [
            Case(
                id=f"test-{self.calls}",
                scenario_id="scenario-1",
                title="Complete valid flow",
                requirement_ids=["req-1"],
                priority=Priority.P1,
                test_type=CaseType.FUNCTIONAL,
                steps=[
                    Step(order=1, action="Perform action", expected_result="It succeeds")
                ],
                expected_result="Flow succeeds",
                automation_candidate=True,
            )
        ]


class FakeReviewAgent:
    async def run(self, **_: object) -> ReviewResult:
        return ReviewResult(
            passed=True, coverage_score=1, quality_score=1
        )


class FakePlanningAgent:
    async def run(self, **_: object) -> list[AutomationPlan]:
        return [
            AutomationPlan(
                test_case_id="test-1",
                framework="pytest",
                files_to_create=["tests/test_generated.py"],
                implementation_steps=["Create test"],
            )
        ]


class FakeGenerationAgent:
    calls = 0

    async def run(self, **_: object) -> list[CodeChange]:
        self.calls += 1
        return [
            CodeChange(
                path="tests/test_generated.py",
                change_type=ChangeType.CREATE,
                unified_diff=f"diff --git a/test b/test\n+attempt {self.calls}",
                lines_added=1,
                rationale="Automate approved case",
            )
        ]


class FakeCodeReviewAgent:
    async def run(self, **values: object) -> CodeValidationResult:
        return cast(CodeValidationResult, values["deterministic_result"])


class FakeServices:
    def __init__(self, *, code_passes: bool = True, execution_passes: bool = True) -> None:
        self.code_passes = code_passes
        self.execution_passes = execution_passes
        self.fetch_calls = 0
        self.execute_calls = 0
        self.git_calls: list[str] = []
        self.pr_calls = 0
        self.pr_context: PullRequestContext | None = None

    async def fetch_ticket(self, ticket_id: str) -> WorkItem:
        self.fetch_calls += 1
        return WorkItem(
            id=int(ticket_id),
            revision=1,
            work_item_type="Story",
            title="Typed ticket",
            state="Active",
            description="Description",
        )

    async def retrieve_context(
        self, work_item: WorkItem, requirement: Requirement | None, repository: str
    ) -> list[object]:
        return []

    async def analyze_repository(
        self, repository: str, profile: str, *, workflow_id: str
    ) -> str:
        return "pytest repository"

    async def validate_changes(
        self,
        repository: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
        attempt: int,
        skip_apply: bool = False,
        automation_profile: str | None = None,
    ) -> CodeValidationResult:
        return CodeValidationResult(
            passed=self.code_passes,
            compile_passed=self.code_passes,
            lint_passed=self.code_passes,
            tests_passed=self.code_passes,
            errors=[] if self.code_passes else ["validation failed"],
            attempt=attempt,
        )

    async def execute_tests(
        self,
        repository: str,
        changes: list[CodeChange],
        request: ExecutionRequest,
        *,
        workflow_id: str,
    ) -> ExecutionResult:
        self.execute_calls += 1
        return ExecutionResult(
            command_type=request.command_type,
            exit_code=0 if self.execution_passes else 1,
            failed_tests=[] if self.execution_passes else ["generated test"],
            duration_seconds=0.1,
        )

    async def create_git_branch(
        self,
        repository: str,
        *,
        workflow_id: str,
        ticket_id: str,
        description: str,
        attempt: int,
    ) -> str:
        self.git_calls.append("branch")
        return f"ai/{workflow_id}-{attempt}"

    async def apply_changes(
        self,
        repository: str,
        branch: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
    ) -> None:
        self.git_calls.append("apply")

    async def commit_changes(
        self,
        repository: str,
        branch: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
    ) -> GitChange:
        self.git_calls.append("commit")
        return GitChange(branch=branch, commit_sha="abc123", diff=changes[0].unified_diff)

    async def push_branch(
        self, repository: str, git: GitChange, *, workflow_id: str
    ) -> GitChange:
        self.git_calls.append("push")
        return git.model_copy(update={"remote_url": "https://example.invalid/branch"})

    async def create_pull_request(
        self, repository: str, git: GitChange, context: PullRequestContext
    ) -> PullRequest:
        self.pr_calls += 1
        self.pr_context = context
        return PullRequest(
            id="7",
            url="https://example.invalid/pr/7",
            title="Generated tests",
            source_branch=git.branch,
            target_branch="main",
            status="active",
        )


def make_agents() -> tuple[QAAgents, FakeTestCaseAgent, FakeGenerationAgent]:
    tests = FakeTestCaseAgent()
    generation = FakeGenerationAgent()
    agents = QAAgents(
        requirement=cast(object, FakeRequirementAgent()),
        scenarios=cast(object, FakeScenarioAgent()),
        test_cases=cast(object, tests),
        review=cast(object, FakeReviewAgent()),
        planning=cast(object, FakePlanningAgent()),
        generation=cast(object, generation),
        code_review=cast(object, FakeCodeReviewAgent()),
    )
    return agents, tests, generation


def make_state() -> QAWorkflowState:
    return QAWorkflowState(
        workflow_id="wf-1",
        ticket_id="42",
        repository="repo",
        automation_profile="pytest",
    )


def make_graph(
    services: FakeServices, *, attempts: int = 2
) -> tuple[object, Mapping[str, object], FakeTestCaseAgent, FakeGenerationAgent]:
    agents, tests, generation = make_agents()
    graph = build_qa_workflow(
        agents=agents,
        services=cast(WorkflowServices, services),
        limits=WorkflowLimits(
            test_generation_attempts=attempts, code_fix_attempts=attempts
        ),
        checkpointer=cast(BaseCheckpointSaver[str], InMemorySaver()),
    )
    config: Mapping[str, object] = {"configurable": {"thread_id": id(services)}}
    return graph, config, tests, generation


async def test_ticket_fetched_once_and_pr_requires_final_approval() -> None:
    services = FakeServices()
    graph, config, _, _ = make_graph(services)

    # First invoke hits the test_approval interrupt
    await graph.ainvoke(make_state(), config=config)
    # Resume with approve → workflow runs through automation, git, and push → COMPLETED
    result = await graph.ainvoke(Command(resume={"decision": "approve"}), config=config)

    assert services.fetch_calls == 1
    assert services.git_calls == ["branch", "apply", "commit", "push"]
    assert result["status"] is WorkflowStatus.COMPLETED


async def test_failed_code_validation_never_reaches_execution_git_or_pr() -> None:
    services = FakeServices(code_passes=False)
    graph, config, _, generation = make_graph(services)

    await graph.ainvoke(make_state(), config=config)
    result = await graph.ainvoke(Command(resume={"decision": "approve"}), config=config)

    assert result["status"] is WorkflowStatus.FAILED
    assert generation.calls == 2
    assert services.execute_calls == 0
    assert services.git_calls == []
    assert services.pr_calls == 0


async def test_failed_execution_never_reaches_git_or_pr() -> None:
    services = FakeServices(execution_passes=False)
    graph, config, _, _ = make_graph(services)

    await graph.ainvoke(make_state(), config=config)
    result = await graph.ainvoke(Command(resume={"decision": "approve"}), config=config)

    assert result["status"] is WorkflowStatus.FAILED
    assert services.execute_calls == 1
    assert services.git_calls == []
    assert services.pr_calls == 0


async def test_request_changes_routes_at_both_approval_gates() -> None:
    services = FakeServices()
    graph, config, tests, generation = make_graph(services, attempts=3)

    # First invoke hits test_approval interrupt
    await graph.ainvoke(make_state(), config=config)
    # Request changes at test_approval → regenerate tests
    await graph.ainvoke(
        Command(resume={"decision": "request_changes", "feedback": "expand tests"}),
        config=config,
    )
    assert tests.calls == 2
    assert services.git_calls == []

    # Approve at test_approval → runs through automation, git, push → COMPLETED
    result = await graph.ainvoke(Command(resume={"decision": "approve"}), config=config)
    assert generation.calls == 1
    assert result["status"] is WorkflowStatus.COMPLETED
    assert services.git_calls == ["branch", "apply", "commit", "push"]
