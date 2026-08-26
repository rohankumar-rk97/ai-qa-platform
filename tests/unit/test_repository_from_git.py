from backend.app.catalog.models import Catalog, Component
from backend.app.services.repository_resolver import (
    collect_repository_candidates,
    resolve_repository_from_git_links,
)
from backend.app.tools.work_item_git import LinkedGitArtifact, parse_git_artifact_url


def _catalog() -> Catalog:
    return Catalog.model_validate(
        {
            "azure_org": "TTL-TBOTECH",
            "azure_project": "TBOTECH",
            "qa_repos": {
                "api": "TTL-QA/tbo-api-automation",
                "ui": "TTL-QA/tbo-playwright-automation",
            },
            "platforms": [{"id": "tbo_holidays", "label": "TBOH"}],
            "components": [
                {
                    "dev_repo": "TTL-TBOHV2/voya-frontend",
                    "product": "travel_gpt",
                    "surface": "ui",
                    "test_repo": "TTL-QA/tbo-playwright-automation",
                    "github_connection_id": "90d3afe8-a008-4d55-9b50-af9ca3ec4d41",
                    "platforms": ["tbo_holidays"],
                },
                {
                    "dev_repo": "TTL-TBOHV2/voya-backend",
                    "product": "travel_gpt",
                    "surface": "api",
                    "test_repo": "TTL-QA/tbo-api-automation",
                    "github_connection_id": "5141ce77-9b54-4bd8-a946-776c00f395ce",
                    "platforms": ["tbo_holidays"],
                },
            ],
        }
    )


def test_parse_github_commit_vstfs() -> None:
    url = (
        "vstfs:///GitHub/Commit/90d3afe8-a008-4d55-9b50-af9ca3ec4d41%2Fabc123def"
    )
    parsed = parse_git_artifact_url(url)
    assert parsed is not None
    assert parsed.kind == "commit"
    assert parsed.connection_id == "90d3afe8-a008-4d55-9b50-af9ca3ec4d41"
    assert parsed.identifier == "abc123def"


def test_resolve_repo_from_linked_commit() -> None:
    catalog = _catalog()
    artifacts = [
        LinkedGitArtifact(
            kind="commit",
            identifier="abc123",
            connection_id="90d3afe8-a008-4d55-9b50-af9ca3ec4d41",
            url="vstfs:///GitHub/Commit/90d3afe8-a008-4d55-9b50-af9ca3ec4d41%2Fabc123",
        )
    ]
    resolved = resolve_repository_from_git_links(catalog, artifacts)
    assert resolved.repository == "TTL-QA/tbo-playwright-automation"
    assert resolved.dev_repo == "TTL-TBOHV2/voya-frontend"
    assert resolved.automation_profile_hint == "python-pytest-playwright"
    assert resolved.source_identifier == "abc123"


def test_resolve_prefers_explicit_override() -> None:
    catalog = _catalog()
    resolved = resolve_repository_from_git_links(
        catalog, [], explicit_repository="TTL-QA/tbo-api-automation"
    )
    assert resolved.repository == "TTL-QA/tbo-api-automation"
    assert resolved.source_kind == "explicit"


def _both_surfaces() -> list[LinkedGitArtifact]:
    return [
        LinkedGitArtifact(
            kind="commit",
            identifier="ui1",
            connection_id="90d3afe8-a008-4d55-9b50-af9ca3ec4d41",
            url="vstfs:///GitHub/Commit/90d3afe8-a008-4d55-9b50-af9ca3ec4d41%2Fui1",
        ),
        LinkedGitArtifact(
            kind="commit",
            identifier="api1",
            connection_id="5141ce77-9b54-4bd8-a946-776c00f395ce",
            url="vstfs:///GitHub/Commit/5141ce77-9b54-4bd8-a946-776c00f395ce%2Fapi1",
        ),
    ]


def test_mixed_surface_links_yield_both_candidates() -> None:
    candidates = collect_repository_candidates(_catalog(), _both_surfaces())
    assert {candidate.surface for candidate in candidates} == {"ui", "api"}


def test_mixed_surfaces_default_to_api_automation() -> None:
    resolved = resolve_repository_from_git_links(_catalog(), _both_surfaces())
    assert resolved.repository == "TTL-QA/tbo-api-automation"
    assert resolved.surface == "api"
    assert resolved.alternative_repositories == ("TTL-QA/tbo-playwright-automation",)


def test_mixed_surfaces_use_ui_when_browser_coverage_is_required() -> None:
    resolved = resolve_repository_from_git_links(
        _catalog(),
        _both_surfaces(),
        ui_required=True,
        selection_reason="Change alters rendered layout",
    )
    assert resolved.repository == "TTL-QA/tbo-playwright-automation"
    assert resolved.surface == "ui"
    assert resolved.selection_reason == "Change alters rendered layout"


def test_component_for_connection() -> None:
    catalog = _catalog()
    component = catalog.component_for_connection("90d3afe8-a008-4d55-9b50-af9ca3ec4d41")
    assert isinstance(component, Component)
    assert component.dev_repo == "TTL-TBOHV2/voya-frontend"
