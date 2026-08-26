"""Test Registry API endpoints.

Provides read access to the test registry (discovered from configured
repositories) and a sync trigger. The registry is used by Phase 1 dedup
and candidacy agents to compare generated tests against existing automation.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from typing import Annotated

import structlog
import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import Field

from backend.app.api.schemas import ApiModel
from backend.app.core.config import Settings, get_settings
from backend.app.core.security import Principal, current_principal

_log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/registry")
Authenticated = Annotated[Principal, Depends(current_principal)]


# ─── Response Schemas ─────────────────────────────────────────────────────────


class RegistryDomain(ApiModel):
    domain: str
    source_repo: str
    test_count: int = 0
    page_object_count: int = 0
    stability_pct: float = 100.0
    last_synced: str = ""


class RegistryTestEntry(ApiModel):
    method: str
    title: str
    file_path: str
    markers: list[str] = Field(default_factory=list)
    surface: str = "ui"
    stability: str = "stable"
    covers: list[str] = Field(default_factory=list)


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _registry_root(settings: Settings) -> Path:
    """Resolve the test registry directory from settings."""
    return settings.knowledge_root / "test_registry"


def _load_domain_file(yaml_path: Path) -> dict[str, object] | None:
    """Load and parse a single registry YAML file. Returns None on failure."""
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        _log.warning("Failed to load registry file", file=yaml_path.name, error=str(exc))
        return None
    if not isinstance(raw, dict):
        return None
    return raw


def _compute_stability_pct(cases: list[dict[str, object]]) -> float:
    """Compute percentage of stable tests from a list of case dicts."""
    if not cases:
        return 100.0
    stable = sum(1 for c in cases if c.get("stability", "stable") == "stable")
    return round((stable / len(cases)) * 100, 1)


# ─── Framework Module Schemas ─────────────────────────────────────────────────


class PageObjectEntry(ApiModel):
    """A page object class from the automation framework."""

    class_name: str
    module: str
    elements_module: str | None = None
    actions: list[str] = Field(default_factory=list)
    selectors_count: int = 0
    domain: str = ""


class FrameworkStructure(ApiModel):
    """Directory structure conventions for the automation framework."""

    apps_dir: str = ""
    tests_dir: str = ""
    core_dir: str = ""
    config_dir: str = ""
    data_dir: str = ""
    app_module_pattern: str = ""
    test_file_pattern: str = ""


class FrameworkOverview(ApiModel):
    """Full automation framework inventory for a repository."""

    framework: str
    profile: str = ""
    source_repo: str
    page_objects: list[PageObjectEntry] = Field(default_factory=list)
    structure: FrameworkStructure = Field(default_factory=FrameworkStructure)
    base_class: str = ""
    available_base_actions: list[str] = Field(default_factory=list)
    generation_rules: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    markers: list[str] = Field(default_factory=list)


# ─── Framework Endpoint ───────────────────────────────────────────────────────


def _find_framework_knowledge(settings: Settings, repo: str) -> dict[str, object] | None:
    """Find and load the framework knowledge YAML for a given repo."""
    knowledge_root = settings.knowledge_root
    if not knowledge_root.is_dir():
        return None

    # Search for YAML files that reference this repo as their framework
    for yaml_file in knowledge_root.glob("*_framework.yaml"):
        data = _load_domain_file(yaml_file)
        if data is None:
            continue
        if data.get("framework") == repo:
            return data

    # Fallback: try matching by filename convention (repo with hyphens → underscores)
    slug = repo.replace("-", "_")
    candidate = knowledge_root / f"{slug}_framework.yaml"
    if candidate.is_file():
        return _load_domain_file(candidate)

    return None


def _collect_page_objects_from_registry(
    settings: Settings, repo: str,
) -> list[PageObjectEntry]:
    """Aggregate all page objects from registry domain files for a repo."""
    root = _registry_root(settings)
    if not root.is_dir():
        return []

    page_objects: list[PageObjectEntry] = []
    seen: set[str] = set()

    for yaml_file in sorted(root.glob("*.yaml")):
        if yaml_file.name.startswith("_"):
            continue
        data = _load_domain_file(yaml_file)
        if data is None:
            continue
        if data.get("source_repo") != repo:
            continue

        domain = str(data.get("domain", yaml_file.stem))
        po_raw = data.get("page_objects_available", [])
        if not isinstance(po_raw, list):
            continue

        for po in po_raw:
            if not isinstance(po, dict):
                continue
            class_name = str(po.get("class_name", ""))
            if not class_name or class_name in seen:
                continue
            seen.add(class_name)

            actions_raw = po.get("actions", [])
            actions = actions_raw if isinstance(actions_raw, list) else []

            page_objects.append(
                PageObjectEntry(
                    class_name=class_name,
                    module=str(po.get("module", "")),
                    elements_module=(
                        po.get("elements_module")
                        if isinstance(po.get("elements_module"), str)
                        else None
                    ),
                    actions=[str(a) for a in actions],
                    selectors_count=(
                        int(po.get("selectors_count", 0))
                        if isinstance(po.get("selectors_count"), int)
                        else 0
                    ),
                    domain=domain,
                )
            )

    return page_objects


@router.get("/framework/{repo}", response_model=FrameworkOverview)
async def get_framework(
    repo: str,
    _: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
) -> FrameworkOverview:
    """Get the automation framework overview for a repository.

    Returns the framework structure, page objects inventory, base class actions,
    generation rules, and other metadata needed to understand the automation
    framework modules available in the repository.
    """
    # Load framework knowledge YAML
    framework_data = _find_framework_knowledge(settings, repo)

    # Collect page objects from registry domain files
    page_objects = _collect_page_objects_from_registry(settings, repo)

    if framework_data is None and not page_objects:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No framework data found for repository '{repo}'.",
        )

    # Build structure from framework knowledge
    structure = FrameworkStructure()
    base_class = ""
    available_base_actions: list[str] = []
    generation_rules: list[str] = []
    dependencies: list[str] = []
    markers: list[str] = []
    framework_name = repo
    profile = ""

    if framework_data:
        framework_name = str(framework_data.get("framework", repo))
        profile = str(framework_data.get("profile", ""))

        # Parse structure
        struct_raw = framework_data.get("structure")
        if isinstance(struct_raw, dict):
            structure = FrameworkStructure(
                apps_dir=str(struct_raw.get("apps_dir", "")),
                tests_dir=str(struct_raw.get("tests_dir", "")),
                core_dir=str(struct_raw.get("core_dir", "")),
                config_dir=str(struct_raw.get("config_dir", "")),
                data_dir=str(struct_raw.get("data_dir", "")),
                app_module_pattern=str(struct_raw.get("app_module_pattern", "")),
                test_file_pattern=str(struct_raw.get("test_file_pattern", "")),
            )

        # Parse page object base class info
        po_raw = framework_data.get("page_object")
        if isinstance(po_raw, dict):
            base_class = str(po_raw.get("base_class", ""))
            actions_raw = po_raw.get("available_actions", [])
            if isinstance(actions_raw, list):
                available_base_actions = [str(a) for a in actions_raw]

        # Parse generation rules
        rules_raw = framework_data.get("generation_rules")
        if isinstance(rules_raw, list):
            generation_rules = [str(r) for r in rules_raw]

        # Parse dependencies
        deps_raw = framework_data.get("dependencies")
        if isinstance(deps_raw, list):
            dependencies = [str(d) for d in deps_raw]

        # Parse markers from test_class section
        tc_raw = framework_data.get("test_class")
        if isinstance(tc_raw, dict):
            markers_raw = tc_raw.get("markers", [])
            if isinstance(markers_raw, list):
                markers = [str(m) for m in markers_raw]

    return FrameworkOverview(
        framework=framework_name,
        profile=profile,
        source_repo=repo,
        page_objects=page_objects,
        structure=structure,
        base_class=base_class,
        available_base_actions=available_base_actions,
        generation_rules=generation_rules,
        dependencies=dependencies,
        markers=markers,
    )


# ─── Domain Endpoints ─────────────────────────────────────────────────────────


@router.get("", response_model=list[RegistryDomain])
async def get_registry(
    _: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
    repo: str | None = Query(default=None),
) -> list[RegistryDomain]:
    """List all test registry domains, optionally filtered by repository.

    Reads from the YAML files in config/knowledge/test_registry/.
    """
    root = _registry_root(settings)
    if not root.is_dir():
        return []

    domains: list[RegistryDomain] = []

    for yaml_file in sorted(root.glob("*.yaml")):
        if yaml_file.name.startswith("_"):
            continue

        data = _load_domain_file(yaml_file)
        if data is None:
            continue

        source_repo = data.get("source_repo", "")
        if repo and source_repo != repo:
            continue

        # Aggregate test count from all test_files
        test_files_raw = data.get("test_files", [])
        test_files = test_files_raw if isinstance(test_files_raw, list) else []
        all_cases: list[dict[str, object]] = []
        for tf in test_files:
            if isinstance(tf, dict):
                all_cases.extend(tf.get("cases", []))

        page_objects = data.get("page_objects_available", [])

        domains.append(
            RegistryDomain(
                domain=data.get("domain", yaml_file.stem),
                source_repo=source_repo,
                test_count=len(all_cases),
                page_object_count=len(page_objects) if isinstance(page_objects, list) else 0,
                stability_pct=_compute_stability_pct(all_cases),
                last_synced=data.get("last_synced", ""),
            )
        )

    return domains


@router.get("/{domain}", response_model=list[RegistryTestEntry])
async def get_registry_domain(
    domain: str,
    _: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[RegistryTestEntry]:
    """List test entries for a specific domain."""
    root = _registry_root(settings)
    yaml_path = root / f"{domain}.yaml"

    if not yaml_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Domain '{domain}' not found in registry.",
        )

    data = _load_domain_file(yaml_path)
    if data is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to parse registry file for domain '{domain}'.",
        )

    entries: list[RegistryTestEntry] = []
    test_files_raw = data.get("test_files", [])
    for tf in test_files_raw if isinstance(test_files_raw, list) else []:
        if not isinstance(tf, dict):
            continue
        file_path = tf.get("path", "")
        for case in tf.get("cases", []):
            if not isinstance(case, dict):
                continue
            entries.append(
                RegistryTestEntry(
                    method=case.get("method", ""),
                    title=case.get("title", ""),
                    file_path=file_path,
                    markers=case.get("markers", []),
                    surface=case.get("surface", "ui"),
                    stability=case.get("stability", "stable"),
                    covers=case.get("covers", []),
                )
            )

    return entries


@router.post("/sync")
async def sync_registry(
    _: Authenticated,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    """Trigger a registry sync from configured repositories.

    Runs the sync script in a subprocess for each repository discovered
    in the local_repos_path or repository_workspace_root.
    """
    repos_path = settings.local_repos_path or settings.repository_workspace_root
    if not repos_path or not repos_path.is_dir():
        _log.warning("sync_registry: no repos path available", repos_path=str(repos_path))
        return {"status": "no_repos_path_configured"}

    # Find directories that look like automation repos (contain a tests/ folder)
    repo_dirs = [
        d for d in sorted(repos_path.iterdir())
        if d.is_dir() and (d / "tests").is_dir()
    ]

    if not repo_dirs:
        return {"status": "no_repositories_found"}

    sync_script = Path("scripts/sync_test_registry.py")
    if not sync_script.is_file():  # noqa: ASYNC240
        _log.error("sync_registry: sync script not found", path=str(sync_script))
        return {"status": "sync_script_missing"}

    # Run sync for each repo in the background
    synced: list[str] = []
    for repo_dir in repo_dirs:
        try:
            await asyncio.to_thread(
                subprocess.run,
                [
                    sys.executable,
                    str(sync_script),
                    "--repo",
                    repo_dir.name,
                    "--repos-path",
                    str(repos_path),
                    "--full",
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
            synced.append(repo_dir.name)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            _log.warning("sync_registry: sync failed for repo", repo=repo_dir.name, error=str(exc))

    _log.info("sync_registry: complete", synced_repos=synced)
    return {"status": "sync_complete", "synced": ",".join(synced) if synced else "none"}
