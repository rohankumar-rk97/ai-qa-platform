from typing import Any, Protocol
from urllib.parse import quote

from backend.app.core.constants import PROTECTED_BRANCHES
from backend.app.core.exceptions import IntegrationError, UnsafeOperationError
from backend.app.tools.azure_devops import AzureDevOpsClient
from backend.app.tools.git import GitProvider


class PullRequestProvider(Protocol):
    async def create_pull_request(
        self,
        repository: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description: str,
    ) -> dict[str, Any]: ...


class AzureReposPullRequestProvider:
    def __init__(
        self,
        client: AzureDevOpsClient,
        allowed_repositories: list[str],
        *,
        allowed_target_branches: frozenset[str] = PROTECTED_BRANCHES,
    ) -> None:
        self.client = client
        self.allowed = frozenset(item.casefold() for item in allowed_repositories)
        self.allowed_targets = frozenset(item.casefold() for item in allowed_target_branches)

    async def create_pull_request(
        self,
        repository: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description: str,
    ) -> dict[str, Any]:
        if not self.allowed or repository.casefold() not in self.allowed:
            raise UnsafeOperationError("Repository is not allowlisted")
        GitProvider.validate_branch(source_branch)
        GitProvider.validate_branch(target_branch, allow_protected=True)
        if target_branch.casefold() not in self.allowed_targets:
            raise UnsafeOperationError("Pull request target branch is not allowed")
        if not title.strip() or len(title) > 400 or len(description) > 20_000:
            raise ValueError("Invalid pull request title or description")
        repository_id = quote(repository, safe="")
        source_ref = quote(f"refs/heads/{source_branch}", safe="")
        target_ref = quote(f"refs/heads/{target_branch}", safe="")
        existing = await self.client.request(
            "GET",
            (
                f"/_apis/git/repositories/{repository_id}/pullrequests"
                f"?searchCriteria.sourceRefName={source_ref}"
                f"&searchCriteria.targetRefName={target_ref}"
                "&searchCriteria.status=active&api-version=7.1"
            ),
        )
        if isinstance(existing, dict):
            values = existing.get("value")
            if isinstance(values, list) and values and isinstance(values[0], dict):
                return values[0]
        result = await self.client.request(
            "POST",
            f"/_apis/git/repositories/{repository_id}/pullrequests?api-version=7.1",
            json={
                "sourceRefName": f"refs/heads/{source_branch}",
                "targetRefName": f"refs/heads/{target_branch}",
                "title": title,
                "description": description,
            },
        )
        if not isinstance(result, dict) or "pullRequestId" not in result:
            raise IntegrationError("Azure Repos returned an invalid pull request")
        return result
