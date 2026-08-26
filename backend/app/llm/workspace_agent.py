"""Workspace-aware Cursor SDK agent for code generation.

Unlike the structured JSON provider (CursorStructuredProvider) that runs with
tools=[] and returns parsed Pydantic models, this agent runs with the FULL Cursor
toolset inside a cloned repository workspace. It reads existing files, creates
new ones, and modifies code directly — then we extract the changes via git diff.

This mirrors the approach used by tbo-qa-agents' Generator Agent (M2), which
runs inside the target test repo with setting_sources=["project"] and lets the
agent write files directly.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path, PurePosixPath

from backend.app.core.exceptions import IntegrationError
from backend.app.models.automation import ChangeType, CodeChange
from backend.app.tools.execution import AllowlistedExecutor

_log = logging.getLogger(__name__)

_DIFF_FILE_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$", re.MULTILINE)
_NEW_FILE_RE = re.compile(r"^new file mode \d+$", re.MULTILINE)
_DELETED_FILE_RE = re.compile(r"^deleted file mode \d+$", re.MULTILINE)

# Maximum diff size we accept from the agent's workspace changes (5 MB).
_MAX_DIFF_BYTES = 5_000_000


class WorkspaceAgentError(IntegrationError):
    """Raised when the workspace agent fails to generate code."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class CursorWorkspaceAgent:
    """Run a Cursor SDK agent with full tools inside a repo workspace.

    The agent receives a detailed prompt describing what test automation to
    generate, reads existing code using file tools, and writes new/modified
    files directly into the workspace. After the agent completes, we extract
    the resulting changes via ``git diff`` and convert them to CodeChange objects
    that the rest of the pipeline (validation, commit, push, PR) consumes.

    Args:
        api_key: Cursor API key for the SDK.
        model: Model identifier (default "auto" lets Cursor choose).
        use_project_settings: Whether to load .cursor project rules from the workspace.
        timeout_seconds: Maximum time for the agent run before cancellation.
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "auto",
        use_project_settings: bool = True,
        timeout_seconds: float = 600,
    ) -> None:
        if not api_key.strip():
            raise ValueError("CURSOR_API_KEY is required for workspace agent")
        self._api_key = api_key.strip()
        self._model = (model or "auto").strip() or "auto"
        self._use_project_settings = use_project_settings
        self._timeout = timeout_seconds

    async def generate_in_workspace(
        self,
        *,
        prompt: str,
        workspace_path: Path,
        executor: AllowlistedExecutor,
    ) -> list[CodeChange]:
        """Run the agent inside workspace_path and return extracted code changes.

        The workspace must be a git repository (cloned by GitProvider). The agent
        modifies files in place; we then diff against HEAD to extract changes.

        Args:
            prompt: The full generation prompt describing what to implement.
            workspace_path: Absolute path to the cloned repo workspace.
            executor: AllowlistedExecutor for running git commands safely.

        Returns:
            List of CodeChange objects representing the agent's modifications.

        Raises:
            WorkspaceAgentError: When the agent fails or produces no changes.
        """
        if not workspace_path.is_dir():  # noqa: ASYNC240
            raise WorkspaceAgentError(
                f"Workspace directory does not exist: {workspace_path}"
            )

        # Ensure workspace is clean before the agent runs.
        workspace_rel = workspace_path.relative_to(executor.root)
        await self._reset_workspace(executor, str(workspace_rel))

        # Run the Cursor agent with full tools inside the workspace.
        _log.info(
            "workspace_agent.starting",
            extra={
                "workspace": str(workspace_path),
                "model": self._model,
                "prompt_length": len(prompt),
            },
        )
        agent_output = await asyncio.to_thread(
            self._run_agent, prompt, workspace_path
        )
        _log.info(
            "workspace_agent.completed",
            extra={
                "workspace": str(workspace_path),
                "output_length": len(agent_output),
            },
        )

        # Extract changes via git diff.
        changes = await self._extract_changes(executor, str(workspace_rel))
        if not changes:
            raise WorkspaceAgentError(
                "Agent completed but produced no file changes in the workspace. "
                "The agent may have failed silently or the prompt was insufficient."
            )

        _log.info(
            "workspace_agent.changes_extracted",
            extra={
                "workspace": str(workspace_path),
                "files_changed": len(changes),
                "total_lines_added": sum(c.lines_added for c in changes),
                "total_lines_removed": sum(c.lines_removed for c in changes),
            },
        )
        return changes

    def _run_agent(self, prompt: str, workspace_path: Path) -> str:
        """Synchronous Cursor SDK call (runs in thread via asyncio.to_thread).

        This runs the agent with full tools and project settings enabled,
        allowing it to read/write files in the workspace.
        """
        try:
            from cursor_sdk import Agent, AgentOptions, CursorAgentError, LocalAgentOptions
        except ImportError as exc:
            raise WorkspaceAgentError(
                "cursor_sdk is not installed. Install with: "
                "pip install cursor-sdk (requires Python >= 3.10)"
            ) from exc

        setting_sources = ["project"] if self._use_project_settings else []

        try:
            with Agent.create(
                AgentOptions(
                    api_key=self._api_key,
                    model=self._model,
                    local=LocalAgentOptions(
                        cwd=str(workspace_path),
                        setting_sources=setting_sources,
                    ),
                ),
            ) as agent:
                run = agent.send(prompt)
                # Consume events to let the agent progress (tool calls, etc.)
                for _event in run.events():
                    pass
                result = run.wait()

            status = getattr(result, "status", None)
            text = getattr(result, "result", None) or ""
            if status == "error":
                raise WorkspaceAgentError(
                    f"Cursor agent run failed with status={status!r}"
                )
            return str(text)
        except CursorAgentError as exc:
            raise WorkspaceAgentError(
                f"Cursor agent failed to start: {exc} "
                f"(retryable={getattr(exc, 'is_retryable', '?')})"
            ) from exc

    async def _reset_workspace(self, executor: AllowlistedExecutor, cwd: str) -> None:
        """Discard any prior uncommitted changes so we start from a clean state."""
        # Reset tracked files to HEAD.
        reset_result = await executor.execute_git(
            ["checkout", "--", "."], cwd=cwd
        )
        if reset_result.exit_code != 0:
            _log.warning(
                "workspace_agent.reset_warning",
                extra={"stderr": reset_result.stderr[:500]},
            )
        # Remove untracked files.
        clean_result = await executor.execute_git(
            ["clean", "-fd"], cwd=cwd
        )
        if clean_result.exit_code != 0:
            _log.warning(
                "workspace_agent.clean_warning",
                extra={"stderr": clean_result.stderr[:500]},
            )

    async def _extract_changes(
        self, executor: AllowlistedExecutor, cwd: str
    ) -> list[CodeChange]:
        """Extract CodeChange objects from the workspace's uncommitted changes.

        Uses ``git diff`` for modified files and ``git ls-files --others`` for
        newly created (untracked) files.
        """
        changes: list[CodeChange] = []

        # Get diff for tracked modified/deleted files.
        diff_result = await executor.execute_git(
            ["diff", "--no-ext-diff", "--no-color", "HEAD"], cwd=cwd
        )
        if diff_result.exit_code != 0:
            raise WorkspaceAgentError(
                f"Failed to extract git diff: {diff_result.stderr[:500]}"
            )

        if diff_result.stdout.strip():
            tracked_changes = self._parse_diff(diff_result.stdout)
            changes.extend(tracked_changes)

        # Get untracked (new) files.
        untracked_result = await executor.execute_git(
            ["ls-files", "--others", "--exclude-standard", "-z"], cwd=cwd
        )
        if untracked_result.exit_code == 0 and untracked_result.stdout.strip():
            workspace_path = executor.resolve_workspace(cwd)
            for filename in untracked_result.stdout.split("\x00"):
                if not filename.strip():
                    continue
                file_path = workspace_path / Path(*PurePosixPath(filename).parts)
                if not file_path.is_file():
                    continue
                # Skip binary / large files.
                try:
                    content = file_path.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                if len(content.encode()) > 1_000_000:
                    continue

                lines = content.splitlines()
                diff_text = self._build_new_file_diff(filename, lines)
                changes.append(
                    CodeChange(
                        path=filename,
                        change_type=ChangeType.CREATE,
                        unified_diff=diff_text,
                        lines_added=len(lines),
                        lines_removed=0,
                        rationale="Generated by workspace agent",
                    )
                )

        return changes

    def _parse_diff(self, diff_output: str) -> list[CodeChange]:
        """Parse a unified diff into individual CodeChange objects."""
        if len(diff_output.encode()) > _MAX_DIFF_BYTES:
            raise WorkspaceAgentError(
                f"Generated diff exceeds {_MAX_DIFF_BYTES // 1_000_000} MB limit"
            )

        chunks = self._split_diff_chunks(diff_output)
        changes: list[CodeChange] = []

        for chunk in chunks:
            path = self._extract_path_from_chunk(chunk)
            if path is None:
                continue

            change_type = self._determine_change_type(chunk)
            added, removed = self._count_lines(chunk)

            changes.append(
                CodeChange(
                    path=path,
                    change_type=change_type,
                    unified_diff=chunk,
                    lines_added=added,
                    lines_removed=removed,
                    rationale="Generated by workspace agent",
                )
            )

        return changes

    @staticmethod
    def _split_diff_chunks(diff_output: str) -> list[str]:
        """Split a multi-file diff into per-file chunks."""
        chunks: list[str] = []
        current: list[str] = []
        for line in diff_output.splitlines(keepends=True):
            if line.startswith("diff --git ") and current:
                chunks.append("".join(current))
                current = [line]
            else:
                current.append(line)
        if current:
            chunks.append("".join(current))
        return chunks

    @staticmethod
    def _extract_path_from_chunk(chunk: str) -> str | None:
        """Extract the file path from a diff chunk header."""
        match = _DIFF_FILE_HEADER_RE.search(chunk)
        if not match:
            return None
        # Use the b/ path (destination) which is accurate for modify/create.
        return match.group(2)

    @staticmethod
    def _determine_change_type(chunk: str) -> ChangeType:
        """Determine whether the diff represents a create, modify, or delete."""
        if _NEW_FILE_RE.search(chunk):
            return ChangeType.CREATE
        if _DELETED_FILE_RE.search(chunk):
            return ChangeType.DELETE
        return ChangeType.MODIFY

    @staticmethod
    def _count_lines(chunk: str) -> tuple[int, int]:
        """Count added and removed lines in a diff chunk."""
        added = 0
        removed = 0
        in_hunk = False
        for line in chunk.splitlines():
            if line.startswith("@@"):
                in_hunk = True
                continue
            if not in_hunk:
                continue
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        return added, removed

    @staticmethod
    def _build_new_file_diff(path: str, lines: list[str]) -> str:
        """Build a unified diff for a newly created file."""
        header = (
            f"diff --git a/{path} b/{path}\n"
            f"new file mode 100644\n"
            f"--- /dev/null\n"
            f"+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n"
        )
        body = "\n".join(f"+{line}" for line in lines)
        if lines and not lines[-1].endswith("\n"):
            body += "\n\\ No newline at end of file"
        return header + body + "\n"
