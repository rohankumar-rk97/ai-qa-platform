"""GitHub Pull Request provider.

Creates pull requests via the GitHub REST API for repositories hosted on GitHub.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from backend.app.core.constants import PROTECTED_BRANCHES
from backend.app.core.exceptions import IntegrationError, UnsafeOperationError
from backend.app.tools.git import GitProvider

_log = logging.getLogger(__name__)


class GitHubPullRequestProvider:
    """Creates pull requests on GitHub repositories via the REST API.

    Implements the same interface as AzureReposPullRequestProvider so both
    can be used interchangeably via the PullRequestProvider protocol.
    """

    def __init__(
        self,
        token: str,
        allowed_repositories: list[str],
        *,
        allowed_target_branches: frozenset[str] = PROTECTED_BRANCHES,
        base_url: str = "https://api.github.com",
        timeout: float = 30.0,
    ) -> None:
        self._token = token
        self.allowed = frozenset(item.casefold() for item in allowed_repositories)
        self.allowed_targets = frozenset(item.casefold() for item in allowed_target_branches)
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    async def create_pull_request(
        self,
        repository: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description: str,
    ) -> dict[str, Any]:
        """Create a PR on GitHub, returning a dict with pullRequestId, url, title, status.

        If an open PR already exists for the same source->target, returns the existing one.
        """
        if not self.allowed or repository.casefold() not in self.allowed:
            raise UnsafeOperationError("Repository is not allowlisted")
        GitProvider.validate_branch(source_branch)
        GitProvider.validate_branch(target_branch, allow_protected=True)
        if target_branch.casefold() not in self.allowed_targets:
            raise UnsafeOperationError("Pull request target branch is not allowed")
        if not title.strip() or len(title) > 400 or len(description) > 20_000:
            raise ValueError("Invalid pull request title or description")

        # Resolve the GitHub owner/repo from the repository identifier.
        owner_repo = self._resolve_owner_repo(repository)

        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers=headers,
            timeout=self._timeout,
        ) as client:
            # Check for existing open PR with same source and target.
            head_param = (
                source_branch
                if ":" in source_branch
                else f"{owner_repo.split('/')[0]}:{source_branch}"
            )
            existing_response = await client.get(
                f"/repos/{owner_repo}/pulls",
                params={
                    "head": head_param,
                    "base": target_branch,
                    "state": "open",
                },
            )
            if existing_response.status_code == 200:
                existing_prs = existing_response.json()
                if existing_prs and isinstance(existing_prs, list) and len(existing_prs) > 0:
                    pr = existing_prs[0]
                    _log.info(
                        "Reusing existing GitHub PR #%d for %s",
                        pr["number"],
                        owner_repo,
                    )
                    return self._normalize_response(pr)

            # Create new PR.
            create_response = await client.post(
                f"/repos/{owner_repo}/pulls",
                json={
                    "title": title,
                    "body": description,
                    "head": source_branch,
                    "base": target_branch,
                },
            )

            if create_response.status_code == 422:
                # GitHub returns 422 if PR already exists or validation fails.
                error_data = create_response.json()
                errors = error_data.get("errors", [])
                # If a PR already exists, try to find and return it.
                for err in errors:
                    if "pull request already exists" in str(err.get("message", "")).lower():
                        # Fetch existing PR.
                        retry_response = await client.get(
                            f"/repos/{owner_repo}/pulls",
                            params={
                                "head": f"{owner_repo.split('/')[0]}:{source_branch}",
                                "base": target_branch,
                                "state": "open",
                            },
                        )
                        if retry_response.status_code == 200:
                            prs = retry_response.json()
                            if prs:
                                return self._normalize_response(prs[0])
                raise IntegrationError(
                    f"GitHub PR creation failed (422): {create_response.text[:500]}"
                )

            if create_response.status_code not in (200, 201):
                raise IntegrationError(
                    f"GitHub returned HTTP {create_response.status_code}: "
                    f"{create_response.text[:500]}"
                )

            pr_data = create_response.json()
            if not isinstance(pr_data, dict) or "number" not in pr_data:
                raise IntegrationError("GitHub returned an invalid pull request response")

            _log.info(
                "Created GitHub PR #%d for %s",
                pr_data["number"],
                owner_repo,
            )
            return self._normalize_response(pr_data)

    def _resolve_owner_repo(self, repository: str) -> str:
        """Resolve a repository identifier to GitHub owner/repo format.

        Supports formats:
        - "owner/repo" (direct)
        - "https://github.com/owner/repo" or "https://github.com/owner/repo.git"
        """
        repo = repository.strip()
        # Handle full GitHub URLs.
        if "github.com" in repo:
            # Extract owner/repo from URL.
            parts = repo.rstrip("/").removesuffix(".git").split("github.com/")
            if len(parts) == 2:
                return parts[1]
        # Already in owner/repo format.
        if "/" in repo and not repo.startswith(("http://", "https://")):
            return repo
        raise ValueError(
            f"Cannot resolve GitHub owner/repo from repository identifier: {repository}"
        )

    @staticmethod
    def _normalize_response(pr: dict[str, Any]) -> dict[str, Any]:
        """Normalize GitHub PR response to match the interface expected by LiveWorkflowServices.

        The service layer expects: pullRequestId, url, title, status
        """
        return {
            "pullRequestId": str(pr["number"]),
            "url": pr.get("html_url", ""),
            "remoteUrl": pr.get("html_url", ""),
            "title": pr.get("title", ""),
            "status": "active" if pr.get("state") == "open" else pr.get("state", "unknown"),
        }
