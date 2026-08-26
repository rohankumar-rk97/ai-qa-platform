from pathlib import Path
from typing import Protocol

from backend.app.models.attachment import AttachmentContext
from backend.app.models.automation import CodeChange, GitChange, PullRequest, PullRequestContext
from backend.app.models.common import KnowledgeItem
from backend.app.models.dom import DOMSnapshot
from backend.app.models.regression import DiffContext
from backend.app.models.requirement import Requirement
from backend.app.models.validation import CodeValidationResult, ExecutionResult
from backend.app.tools.azure_devops import WorkItem
from backend.app.tools.execution import AllowlistedExecutor, ExecutionRequest
from backend.app.tools.work_item_git import LinkedGitArtifact


class WorkflowServices(Protocol):
    """External I/O boundary; agents never receive this dependency."""

    @property
    def git_executor(self) -> AllowlistedExecutor: ...

    async def fetch_ticket(self, ticket_id: str) -> WorkItem: ...

    async def extract_attachment_context(self, work_item: WorkItem) -> AttachmentContext: ...

    async def retrieve_context(
        self, work_item: WorkItem, requirement: Requirement | None, repository: str
    ) -> list[KnowledgeItem]: ...

    async def analyze_repository(
        self, repository: str, profile: str, *, workflow_id: str
    ) -> str: ...

    async def generate_in_workspace(
        self,
        repository: str,
        *,
        workflow_id: str,
    ) -> Path: ...

    async def generate_workspace_automation(
        self,
        repository: str,
        *,
        prompt: str,
        workflow_id: str,
    ) -> list[CodeChange]: ...

    async def validate_changes(
        self,
        repository: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
        attempt: int,
        skip_apply: bool = False,
        automation_profile: str | None = None,
    ) -> CodeValidationResult: ...

    async def execute_tests(
        self,
        repository: str,
        changes: list[CodeChange],
        request: ExecutionRequest,
        *,
        workflow_id: str,
    ) -> ExecutionResult: ...

    async def create_git_branch(
        self,
        repository: str,
        *,
        workflow_id: str,
        ticket_id: str,
        description: str,
        attempt: int,
    ) -> str: ...

    async def apply_changes(
        self,
        repository: str,
        branch: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
    ) -> None: ...

    async def commit_changes(
        self,
        repository: str,
        branch: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
    ) -> GitChange: ...

    async def push_branch(
        self, repository: str, git: GitChange, *, workflow_id: str
    ) -> GitChange: ...

    async def create_pull_request(
        self, repository: str, git: GitChange, context: PullRequestContext
    ) -> PullRequest: ...

    async def inspect_dom(
        self, urls: list[str], *, workflow_id: str
    ) -> list[DOMSnapshot]: ...

    async def fetch_commit_diff(
        self,
        linked_git: list[LinkedGitArtifact],
        *,
        workflow_id: str,
    ) -> DiffContext: ...
