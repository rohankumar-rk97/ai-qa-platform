from pathlib import Path
from typing import Any, cast

import pytest
from backend.app.core.exceptions import UnsafeOperationError
from backend.app.main import app
from backend.app.tools.azure_devops import (
    AzureDevOpsClient,
    AzureDevOpsWorkItemProvider,
    WorkItem,
)
from backend.app.tools.execution import (
    AllowlistedExecutor,
    CommandResult,
    CommandType,
    CommandValidator,
    ExecutionRequest,
)
from backend.app.tools.git import GitProvider
from pydantic import ValidationError


class FakeAzureClient:
    organization_url = "https://dev.azure.com/org"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None]] = []

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: object = None,
        scope: str = "project",
        base_url: str | None = None,
    ) -> Any:
        self.calls.append((path, scope, base_url))
        if "/comments?" in path:
            return {
                "comments": [
                    {
                        "id": 5,
                        "text": "Investigated",
                        "createdBy": {"displayName": "QA User"},
                        "createdDate": "2026-08-07T10:00:00Z",
                    }
                ]
            }
        return {
            "id": 42,
            "rev": 3,
            "fields": {
                "System.WorkItemType": "User Story",
                "System.Title": "Typed ticket",
                "System.State": "Active",
                "System.Description": "<p>Description</p>",
                "Microsoft.VSTS.Common.AcceptanceCriteria": "<li>First</li><li>Second</li>",
                "System.Tags": "api; security",
                "System.TeamProject": "TBO-Charter 2024",
            },
            "relations": [
                {
                    "rel": "AttachedFile",
                    "url": "https://dev.azure.com/org/_apis/wit/attachments/"
                    "11111111-1111-1111-1111-111111111111",
                    "attributes": {"name": "evidence.txt", "resourceSize": 12},
                }
            ],
        }

    async def download(self, path: str, *, max_bytes: int, scope: str = "project") -> bytes:
        return b"bounded"


class FakeGitExecutor:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[list[str]] = []

    async def execute_git(self, args: list[str], *, cwd: str | Path) -> CommandResult:
        self.calls.append(args)
        if args == ["branch", "--show-current"]:
            output = "feature/safe\n"
        elif args == ["rev-parse", "HEAD"]:
            output = "abc123\n"
        else:
            output = ""
        return CommandResult(0, output, "", 0.01)


async def test_work_item_provider_returns_typed_work_item() -> None:
    provider = AzureDevOpsWorkItemProvider(
        cast(AzureDevOpsClient, FakeAzureClient())
    )
    item = await provider.get_work_item("42")

    assert isinstance(item, WorkItem)
    assert item.acceptance_criteria == ["First", "Second"]
    assert item.comments[0].author == "QA User"
    assert item.attachments[0].name == "evidence.txt"


async def test_work_item_is_read_org_scoped_and_comments_use_owning_project() -> None:
    client = FakeAzureClient()
    await AzureDevOpsWorkItemProvider(cast(AzureDevOpsClient, client)).get_work_item("42")

    item_call, comments_call = client.calls
    # Ids are unique org-wide; project scoping 404s tickets owned by another project.
    assert item_call[1] == "organization"
    assert comments_call[2] == "https://dev.azure.com/org/TBO-Charter%202024"


async def test_attachment_download_validates_identifier() -> None:
    provider = AzureDevOpsWorkItemProvider(
        cast(AzureDevOpsClient, FakeAzureClient())
    )
    with pytest.raises(ValueError):
        await provider.download_attachment(42, "../../secret")


async def test_attachment_download_is_bounded_to_ticket_metadata() -> None:
    provider = AzureDevOpsWorkItemProvider(
        cast(AzureDevOpsClient, FakeAzureClient())
    )
    content = await provider.download_attachment(
        42, "11111111-1111-1111-1111-111111111111", max_bytes=32
    )
    assert content == b"bounded"


def test_execution_request_rejects_command_injection() -> None:
    with pytest.raises(ValidationError):
        ExecutionRequest(
            automation_profile="python-pytest-playwright",
            command_type=CommandType.TARGETED_TEST,
            target="tests/test_api.py; rm -rf /",
        )


def test_command_validator_resolves_only_profile_command(tmp_path: Path) -> None:
    profile = tmp_path / "safe.yaml"
    profile.write_text(
        """
name: safe
validation:
  compile_command: "python -m compileall {target}"
  lint_command: "ruff check {target}"
  unit_test_command: "pytest -q"
  targeted_test_command: "pytest -q {target}"
safety:
  allowed_command_types: [compile, lint, unit_test, targeted_test]
""",
        encoding="utf-8",
    )
    request = ExecutionRequest(
        automation_profile="safe",
        command_type=CommandType.TARGETED_TEST,
        target="tests/test_api.py",
    )

    resolved = CommandValidator(tmp_path).resolve(request)
    assert resolved.executable == "pytest"
    assert resolved.args == ("-q", "tests/test_api.py")


def test_command_validator_rejects_unknown_profile(tmp_path: Path) -> None:
    request = ExecutionRequest(
        automation_profile="missing",
        command_type=CommandType.UNIT_TEST,
    )
    with pytest.raises(UnsafeOperationError):
        CommandValidator(tmp_path).resolve(request)


async def test_git_commit_stages_only_explicit_paths(tmp_path: Path) -> None:
    executor = FakeGitExecutor(tmp_path)
    provider = GitProvider(
        cast(AllowlistedExecutor, executor), ["https://example.invalid/repo"]
    )

    sha = await provider.commit("repo", "Add generated test", ["tests/test_generated.py"])

    assert sha == "abc123"
    assert ["add", "--", "tests/test_generated.py"] in executor.calls
    assert all("--all" not in call for call in executor.calls)


def test_requested_workflow_routes_and_health_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    workflow = "/api/v1/workflows/{workflow_id}"
    assert {
        "/health",
        f"{workflow}/status",
        f"{workflow}/test-cases",
        f"{workflow}/approve",
        f"{workflow}/reject",
        f"{workflow}/cancel",
        f"{workflow}/automation",
        f"{workflow}/diff",
        f"{workflow}/create-pr",
    } <= paths
