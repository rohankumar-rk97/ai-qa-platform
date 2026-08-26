import asyncio
import os
import sys
from pathlib import Path
from typing import cast

import pytest
from backend.app.api.schemas import WorkflowCreate
from backend.app.core.exceptions import UnsafeOperationError
from backend.app.models.automation import ChangeType, CodeChange
from backend.app.tools.azure_devops import AzureDevOpsClient
from backend.app.tools.azure_repos import AzureReposPullRequestProvider
from backend.app.tools.execution import AllowlistedExecutor, CommandResult, ResolvedCommand
from backend.app.tools.git import GitProvider
from pydantic import ValidationError


def test_workflow_rejects_path_repository() -> None:
    with pytest.raises(ValidationError):
        WorkflowCreate(ticket_id="123", repository="../secret", automation_profile="default")


@pytest.mark.parametrize("branch", ["main", "master", "feature/../main", "-unsafe"])
def test_git_rejects_protected_or_invalid_branches(branch: str) -> None:
    with pytest.raises(UnsafeOperationError):
        GitProvider.validate_branch(branch)


def test_executor_confines_workspace(tmp_path: Path) -> None:
    executor = AllowlistedExecutor(tmp_path)
    with pytest.raises(UnsafeOperationError):
        executor.resolve_workspace("../outside")


def test_executor_has_no_raw_command_boundary(tmp_path: Path) -> None:
    executor = AllowlistedExecutor(tmp_path)
    assert not hasattr(executor, "run")


def _change(path: str, patch: str) -> CodeChange:
    return CodeChange(
        path=path,
        change_type=ChangeType.MODIFY,
        unified_diff=patch,
        rationale="test",
    )


def test_patch_rejects_multiple_files_traversal_and_symlinks(tmp_path: Path) -> None:
    workspace = tmp_path / "workflow"
    workspace.mkdir()
    (workspace / "linked.py").symlink_to(tmp_path / "outside.py")
    provider = GitProvider(AllowlistedExecutor(tmp_path), ["repo"])
    multi_file = """diff --git a/one.py b/one.py
--- a/one.py
+++ b/one.py
@@ -1 +1 @@
-one
+changed
diff --git a/two.py b/two.py
--- a/two.py
+++ b/two.py
@@ -1 +1 @@
-two
+changed
"""
    traversal = """diff --git a/../outside.py b/../outside.py
--- a/../outside.py
+++ b/../outside.py
@@ -1 +1 @@
-old
+new
"""
    symlink = """diff --git a/linked.py b/linked.py
--- a/linked.py
+++ b/linked.py
@@ -1 +1 @@
-old
+new
"""
    with pytest.raises(UnsafeOperationError, match="exactly one"):
        provider.validate_changes("workflow", [_change("one.py", multi_file)])
    with pytest.raises(UnsafeOperationError):
        provider.validate_changes("workflow", [_change("safe.py", traversal)])
    with pytest.raises(UnsafeOperationError, match="symlink"):
        provider.validate_changes("workflow", [_change("linked.py", symlink)])


class _IndexExecutor(AllowlistedExecutor):
    def __init__(self, root: Path, names: list[str]) -> None:
        super().__init__(root)
        self.names = names

    async def execute_git(
        self, args: list[str], *, cwd: str | Path, input_bytes: bytes | None = None
    ) -> CommandResult:
        del args, cwd, input_bytes
        return CommandResult(0, chr(0).join([*self.names, ""]), "", 0.0)


async def test_repository_index_ignores_unsafe_paths(tmp_path: Path) -> None:
    workspace = tmp_path / "workflow"
    (workspace / "src").mkdir(parents=True)
    (workspace / "node_modules").mkdir()
    (workspace / "src" / "example.py").write_text(
        "import os\nclass Example:\n    def run(self):\n        return os.getcwd()\n",
        encoding="utf-8",
    )
    (workspace / "src" / "binary.py").write_bytes(bytes([0]) + b"binary")
    (workspace / "node_modules" / "ignored.ts").write_text("export const x = 1")
    (workspace / "notes.txt").write_text("unsupported")
    (workspace / "src" / "link.ts").symlink_to(workspace / "node_modules" / "ignored.ts")
    names = [
        "src/example.py",
        "src/binary.py",
        "node_modules/ignored.ts",
        "notes.txt",
        "src/link.ts",
    ]
    documents = await GitProvider(_IndexExecutor(tmp_path, names), ["repo"]).documents(
        "repo", "workflow"
    )
    assert [document.path for document in documents] == ["src/example.py"]
    assert documents[0].metadata["classes"] == ["Example"]
    assert "run" in documents[0].metadata["methods"]


def test_xml_reports_handle_failures_malformed_and_xxe(tmp_path: Path) -> None:
    workspace = tmp_path / "workflow"
    workspace.mkdir()
    (workspace / "TEST-results.xml").write_text(
        '<testsuite tests="2" failures="1" errors="0" skipped="0">'
        '<testcase classname="pkg.Test" name="passes"/>'
        '<testcase classname="pkg.Test" name="fails"><failure>boom</failure></testcase>'
        "</testsuite>",
        encoding="utf-8",
    )
    executor = AllowlistedExecutor(tmp_path)
    totals, failed = executor.parse_test_reports("workflow")
    assert totals == {"tests": 2, "failures": 1, "errors": 0, "skipped": 0}
    assert failed == ["pkg.Test::fails"]
    (workspace / "pytest-malformed.xml").write_text("<testsuite>", encoding="utf-8")
    (workspace / "junit-xxe.xml").write_text(
        '<!DOCTYPE x [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<testsuite tests="1"><testcase name="x">&xxe;</testcase></testsuite>',
        encoding="utf-8",
    )
    totals, failed = executor.parse_test_reports("workflow")
    assert totals["errors"] == 2
    assert len([name for name in failed if name.startswith("malformed-report:")]) == 2


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group assertion")
async def test_timeout_kills_descendant_processes(tmp_path: Path) -> None:
    workspace = tmp_path / "workflow"
    workspace.mkdir()
    marker = workspace / "descendant-survived"
    child = f"import time;time.sleep(1);open({str(marker)!r},'w').write('bad')"
    script = (
        "import subprocess,sys,time;"
        f"subprocess.Popen([sys.executable,'-c',{child!r}]);"
        "time.sleep(30)"
    )
    executable = Path(sys.executable).name
    executor = AllowlistedExecutor(
        tmp_path,
        allowed_executables=frozenset({executable}),
        timeout_seconds=0.2,
    )
    result = await executor.execute_profile(
        ResolvedCommand(executable, ("-c", script)), cwd="workflow"
    )
    assert result.timed_out
    await asyncio.sleep(1.2)
    assert not marker.exists()


class _ExistingPullRequestClient:
    def __init__(self) -> None:
        self.methods: list[str] = []

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, object] | list[dict[str, object]] | None = None,
    ) -> dict[str, object]:
        del path, json
        self.methods.append(method)
        return {"value": [{"pullRequestId": 42, "status": "active"}]}


async def test_azure_repos_reuses_existing_active_pull_request() -> None:
    client = _ExistingPullRequestClient()
    provider = AzureReposPullRequestProvider(
        cast(AzureDevOpsClient, client),
        ["repo"],
    )

    result = await provider.create_pull_request(
        "repo",
        "ai-qa/123-safe-change",
        "main",
        "Generated QA coverage",
        "Validated automation changes.",
    )

    assert result["pullRequestId"] == 42
    assert client.methods == ["GET"]
