"""Extract GitHub / Azure Repos commit and PR links from Azure work item relations."""

from __future__ import annotations

import re
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict

# Azure → GitHub service connection artifact links.
_GITHUB_VSTFS_RE = re.compile(
    r"vstfs:///GitHub/(?P<kind>PullRequest|Commit)/(?P<conn>[0-9a-fA-F-]+)%2[fF](?P<ident>.+)$",
    re.IGNORECASE,
)
# Native Azure Repos git links: projectId/repoId/commitSha (or similar).
_AZURE_GIT_VSTFS_RE = re.compile(
    r"vstfs:///Git/(?P<kind>Commit|PullRequestId)/(?P<body>.+)$",
    re.IGNORECASE,
)


class LinkedGitArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str  # commit | pull_request
    identifier: str  # commit SHA or PR number
    connection_id: str | None = None  # Azure→GitHub connection GUID when present
    azure_repo_id: str | None = None  # Azure Repos repository GUID when present
    url: str
    name: str | None = None


def parse_git_artifact_url(url: str) -> LinkedGitArtifact | None:
    """Parse a single ArtifactLink URL into a git commit/PR reference."""
    text = url.strip()
    github = _GITHUB_VSTFS_RE.match(text)
    if github:
        kind = "pull_request" if github.group("kind").lower() == "pullrequest" else "commit"
        return LinkedGitArtifact(
            kind=kind,
            identifier=unquote(github.group("ident")),
            connection_id=github.group("conn"),
            url=text,
        )

    azure = _AZURE_GIT_VSTFS_RE.match(text)
    if azure:
        kind = (
            "pull_request"
            if azure.group("kind").lower() == "pullrequestid"
            else "commit"
        )
        parts = [unquote(part) for part in azure.group("body").split("%2F")]
        if len(parts) < 2:
            parts = [unquote(part) for part in azure.group("body").split("/")]
        # Typical: [projectId, repoId, commitSha] or [projectId, repoId, prId]
        repo_id = parts[1] if len(parts) >= 2 else None
        ident = parts[-1] if parts else ""
        if not ident:
            return None
        return LinkedGitArtifact(
            kind=kind,
            identifier=ident,
            azure_repo_id=repo_id,
            url=text,
        )
    return None


def extract_linked_git_artifacts(relations: list[object]) -> list[LinkedGitArtifact]:
    """Pull commit/PR ArtifactLinks from work item relations."""
    artifacts: list[LinkedGitArtifact] = []
    seen: set[tuple[str, str, str]] = set()
    for relation in relations:
        if not isinstance(relation, dict) or relation.get("rel") != "ArtifactLink":
            continue
        url = str(relation.get("url", ""))
        parsed = parse_git_artifact_url(url)
        if parsed is None:
            continue
        attributes = relation.get("attributes")
        name = None
        if isinstance(attributes, dict) and attributes.get("name"):
            name = str(attributes["name"])
            parsed = parsed.model_copy(update={"name": name})
        key = (
            parsed.kind,
            (parsed.connection_id or parsed.azure_repo_id or "").casefold(),
            parsed.identifier.casefold(),
        )
        if key in seen:
            continue
        seen.add(key)
        artifacts.append(parsed)
    return artifacts


def preferred_git_artifacts(artifacts: list[LinkedGitArtifact]) -> list[LinkedGitArtifact]:
    """Prefer commits when present; otherwise PRs. Stable order preserved."""
    commits = [item for item in artifacts if item.kind == "commit"]
    return commits or [item for item in artifacts if item.kind == "pull_request"]
