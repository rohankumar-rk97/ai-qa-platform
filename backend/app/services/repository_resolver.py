"""Resolve the automation repository from an Azure work item's linked git commits."""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.catalog.models import Catalog, Component
from backend.app.core.exceptions import ConfigurationError
from backend.app.tools.work_item_git import (
    LinkedGitArtifact,
    preferred_git_artifacts,
)


@dataclass(frozen=True, slots=True)
class ResolvedRepository:
    """Repository chosen for the workflow, with provenance from the work item."""

    repository: str
    """Allowlisted clone/PR target (usually the catalog test_repo)."""

    dev_repo: str | None
    """Development repository that owned the linked commit/PR, when known."""

    component_product: str | None
    automation_profile_hint: str | None
    source_kind: str | None
    source_identifier: str | None
    connection_id: str | None
    surface: str | None = None
    selection_reason: str | None = None
    alternative_repositories: tuple[str, ...] = ()
    """Repositories that also matched but were not chosen."""


@dataclass(frozen=True, slots=True)
class RepositoryCandidate:
    """One automation repository the work item's git links point at."""

    artifact: LinkedGitArtifact
    component: Component

    @property
    def repository(self) -> str:
        return self.component.test_repo

    @property
    def surface(self) -> str:
        return self.component.surface


def resolve_repository_from_git_links(
    catalog: Catalog,
    artifacts: list[LinkedGitArtifact],
    *,
    explicit_repository: str | None = None,
    ui_required: bool | None = None,
    selection_reason: str | None = None,
) -> ResolvedRepository:
    """Map work-item git links → catalog component → allowlisted repository.

    Resolution order:
    1. Explicit repository (manual override), validated against catalog allowlist
    2. GitHub connection GUID → catalog ``github_connection_id``
    3. Azure Repos repository id → catalog ``azure_repository``

    When links span both automation repos, ``ui_required`` decides the surface; the
    default is API coverage.
    """
    if explicit_repository and explicit_repository.strip():
        repo = explicit_repository.strip()
        _ensure_allowed(catalog, repo)
        component = catalog.component_for_repository(repo)
        return ResolvedRepository(
            repository=repo,
            dev_repo=component.dev_repo if component else None,
            component_product=component.product if component else None,
            automation_profile_hint=_profile_hint(component),
            source_kind="explicit",
            source_identifier=None,
            connection_id=None,
            surface=component.surface if component else None,
        )

    candidates = collect_repository_candidates(catalog, artifacts)
    chosen = select_candidate(candidates, ui_required=ui_required)
    return build_resolved_repository(catalog, chosen, candidates, selection_reason)


def collect_repository_candidates(
    catalog: Catalog, artifacts: list[LinkedGitArtifact]
) -> list[RepositoryCandidate]:
    """Map linked commits/PRs to catalog components, one candidate per test repo."""
    preferred = preferred_git_artifacts(artifacts)
    if not preferred:
        raise ConfigurationError(
            "No git commit or pull request is linked on the Azure work item. "
            "Attach a Fixed in Commit / PR link, or pass repository explicitly."
        )

    by_test_repo: dict[str, RepositoryCandidate] = {}
    unresolved: list[str] = []
    for artifact in preferred:
        component = _component_for_artifact(catalog, artifact)
        if component is None:
            label = artifact.connection_id or artifact.azure_repo_id or artifact.identifier
            unresolved.append(f"{artifact.kind}:{label}")
            continue
        by_test_repo.setdefault(
            component.test_repo, RepositoryCandidate(artifact=artifact, component=component)
        )

    if not by_test_repo:
        detail = ", ".join(unresolved[:5]) or "unknown"
        raise ConfigurationError(
            "Linked git commit/PR could not be mapped to the QA catalog. "
            f"Unmapped links: {detail}. "
            "Add github_connection_id (or azure_repository) on the component, "
            "or pass repository explicitly."
        )
    return [by_test_repo[key] for key in sorted(by_test_repo)]


def select_candidate(
    candidates: list[RepositoryCandidate], *, ui_required: bool | None = None
) -> RepositoryCandidate:
    """Apply the API-first coverage policy; UI wins only when the change needs a browser."""
    if len(candidates) == 1:
        return candidates[0]
    wanted = "ui" if ui_required else "api"
    for candidate in candidates:
        if candidate.surface == wanted:
            return candidate
    return candidates[0]


def build_resolved_repository(
    catalog: Catalog,
    chosen: RepositoryCandidate,
    candidates: list[RepositoryCandidate],
    selection_reason: str | None = None,
) -> ResolvedRepository:
    _ensure_allowed(catalog, chosen.repository)
    return ResolvedRepository(
        repository=chosen.repository,
        dev_repo=chosen.component.dev_repo,
        component_product=chosen.component.product,
        automation_profile_hint=_profile_hint(chosen.component),
        source_kind=chosen.artifact.kind,
        source_identifier=chosen.artifact.identifier,
        connection_id=chosen.artifact.connection_id,
        surface=chosen.surface,
        selection_reason=selection_reason,
        alternative_repositories=tuple(
            candidate.repository
            for candidate in candidates
            if candidate.repository != chosen.repository
        ),
    )


def _component_for_artifact(
    catalog: Catalog, artifact: LinkedGitArtifact
) -> Component | None:
    if artifact.connection_id:
        component = catalog.component_for_connection(artifact.connection_id)
        if component is not None:
            return component
    if artifact.azure_repo_id:
        key = artifact.azure_repo_id.casefold()
        for component in catalog.components:
            if component.azure_repository and component.azure_repository.casefold() == key:
                return component
    return None


def _profile_hint(component: Component | None) -> str | None:
    if component is None:
        return None
    if component.surface == "ui":
        if component.test_repo and "voya-playwright" in component.test_repo:
            return "python-pytest-playwright-voya"
        return "python-pytest-playwright"
    if component.surface == "api":
        return "java-restassured"
    return None


def _ensure_allowed(catalog: Catalog, repository: str) -> None:
    allowed = {item.casefold() for item in catalog.allowed_repositories()}
    if repository.casefold() not in allowed:
        raise ConfigurationError(f"Repository is not allowlisted in the QA catalog: {repository}")
