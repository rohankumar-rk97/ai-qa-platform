"""Resolve workflow repository from an Azure ticket's linked git commit/PR."""

from __future__ import annotations

import asyncio
from pathlib import Path

from backend.app.agents.qa import AutomationSurfaceAgent
from backend.app.catalog import load_catalog
from backend.app.core.config import Settings
from backend.app.core.logging import get_logger
from backend.app.core.observability import sanitize_error
from backend.app.services.repository_resolver import (
    RepositoryCandidate,
    ResolvedRepository,
    build_resolved_repository,
    collect_repository_candidates,
    resolve_repository_from_git_links,
    select_candidate,
)
from backend.app.tools.ado_auth import resolve_ado_credential
from backend.app.tools.azure_devops import AzureDevOpsClient, AzureDevOpsWorkItemProvider, WorkItem

logger = get_logger(component="repository_resolution")

# Bounded so an ambiguous ticket cannot stall workflow creation; on timeout the
# API-first default applies.
SURFACE_DECISION_TIMEOUT_SECONDS = 45.0


async def resolve_repository_for_ticket(
    settings: Settings,
    ticket_id: str,
    *,
    explicit_repository: str | None = None,
    surface_agent: AutomationSurfaceAgent | None = None,
) -> ResolvedRepository:
    """Pick the allowlisted automation repo for a workflow.

    When ``explicit_repository`` is set it wins (still allowlisted). Otherwise the
    Azure work item is fetched and linked git commits/PRs are mapped through the
    QA catalog (``github_connection_id`` → component → ``test_repo``). If the links
    span both automation repos, an agent judges whether the change needs browser
    coverage; API automation is preferred.
    """
    catalog = load_catalog(Path(settings.qa_catalog_path))
    if explicit_repository and explicit_repository.strip():
        return resolve_repository_from_git_links(
            catalog, [], explicit_repository=explicit_repository
        )

    credential = resolve_ado_credential(settings)
    organization = settings.azure_devops_org or catalog.organization()
    project = settings.azure_devops_project or catalog.project()
    client = AzureDevOpsClient(
        organization,
        project,
        credential.secret,
        auth_mode=credential.mode,
    )
    try:
        work_item = await AzureDevOpsWorkItemProvider(client).get_work_item(ticket_id)
    finally:
        await client.close()

    candidates = collect_repository_candidates(catalog, work_item.linked_git)
    if len(candidates) == 1:
        return build_resolved_repository(catalog, candidates[0], candidates)

    ui_required, reason = await _decide_surface(surface_agent, work_item, candidates)
    chosen = select_candidate(candidates, ui_required=ui_required)
    logger.info(
        "repository_surface_selected",
        ticket_id=ticket_id,
        repository=chosen.repository,
        surface=chosen.surface,
        ui_required=ui_required,
        candidates=[candidate.repository for candidate in candidates],
    )
    return build_resolved_repository(catalog, chosen, candidates, reason)


async def _decide_surface(
    agent: AutomationSurfaceAgent | None,
    work_item: WorkItem,
    candidates: list[RepositoryCandidate],
) -> tuple[bool, str]:
    if agent is None:
        return False, "Defaulted to API automation; no surface agent configured."
    try:
        decision = await asyncio.wait_for(
            agent.run(
                ticket_id=str(work_item.id),
                ticket=_ticket_summary(work_item),
                candidates=[
                    f"{candidate.surface}: {candidate.component.dev_repo} "
                    f"-> {candidate.repository}"
                    for candidate in candidates
                ],
            ),
            timeout=SURFACE_DECISION_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        # A failed judgement must never block workflow creation; degrade to API-first.
        logger.warning(
            "repository_surface_decision_failed",
            ticket_id=str(work_item.id),
            error=sanitize_error(exc),
        )
        return False, "Defaulted to API automation; the surface decision was unavailable."
    return decision.ui_required, decision.reason


def _ticket_summary(work_item: WorkItem) -> str:
    parts = [f"Title: {work_item.title}", f"Type: {work_item.work_item_type}"]
    if work_item.description:
        parts.append(f"Description: {work_item.description}")
    if work_item.acceptance_criteria:
        criteria = "\n".join(f"- {item}" for item in work_item.acceptance_criteria)
        parts.append(f"Acceptance criteria:\n{criteria}")
    return "\n".join(parts)
