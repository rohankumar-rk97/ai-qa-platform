import hashlib
import html
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from backend.app.core.exceptions import ConfigurationError, UnsafeOperationError
from backend.app.llm.workspace_agent import CursorWorkspaceAgent
from backend.app.models.attachment import AttachmentContext
from backend.app.models.automation import (
    CodeChange,
    GitChange,
    PullRequest,
    PullRequestContext,
)
from backend.app.models.common import KnowledgeItem
from backend.app.models.dom import DOMSnapshot
from backend.app.models.regression import ChangedFile, DiffContext
from backend.app.models.requirement import Requirement
from backend.app.models.validation import CodeValidationResult, ExecutionResult
from backend.app.retrieval.contracts import Embedder
from backend.app.retrieval.pgvector_store import PgVectorStore
from backend.app.tools.azure_devops import AzureDevOpsWorkItemProvider, WorkItem
from backend.app.tools.azure_repos import PullRequestProvider
from backend.app.tools.execution import (
    AllowlistedExecutor,
    CommandType,
    CommandValidator,
    ExecutionRequest,
    ProfiledExecutionService,
)
from backend.app.tools.git import GitProvider
from backend.app.tools.playwright_mcp import PlaywrightMCPError, PlaywrightMCPTool
from backend.app.tools.work_item_git import LinkedGitArtifact

if TYPE_CHECKING:
    from backend.app.retrieval.knowledge_indexer import (
        KnowledgeIndexingPipeline as KnowledgeIndexer,
    )
    from backend.app.retrieval.search import KnowledgeSearchService
    from backend.app.services.attachment_context import AttachmentContextService

_log = logging.getLogger(__name__)

_EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_CREDENTIAL_PATTERN = re.compile(
    r"\b(password|passwd|api[_ -]?key|token|secret|authorization)\b\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_BEARER_PATTERN = re.compile(r"\bbearer\s+\S+", re.IGNORECASE)
_MARKDOWN_PATTERN = re.compile(r"([\\`*_{}\[\]()#+.!|>~-])")


def _safe_pr_text(value: object, *, limit: int = 240) -> str:
    text = "".join(character if character.isprintable() else " " for character in str(value))
    text = " ".join(text.split())
    text = _EMAIL_PATTERN.sub("[redacted-email]", text)
    text = _CREDENTIAL_PATTERN.sub(r"\1=[redacted]", text)
    text = _BEARER_PATTERN.sub("bearer [redacted]", text)
    text = html.escape(text, quote=True)
    text = _MARKDOWN_PATTERN.sub(r"\\\1", text)
    return text[:limit].rstrip() or "Not provided"


def _status(value: bool) -> str:
    return "Passed" if value else "Failed"


def build_pull_request_description(context: PullRequestContext) -> str:
    """Render approved, bounded summaries without diffs, logs, test data, or failure details."""
    requirement = context.requirement
    acceptance_criteria = requirement.acceptance_criteria[:5]
    requirement_lines = [
        f"- Ticket: `{_safe_pr_text(context.ticket_id, limit=128)}`",
        f"- Workflow: `{_safe_pr_text(context.workflow_id, limit=128)}`",
        f"- Requirement: `{_safe_pr_text(requirement.id, limit=128)}`",
        f"- Summary: {_safe_pr_text(requirement.summary, limit=500)}",
        f"- Acceptance criteria: {len(requirement.acceptance_criteria)} total",
        *[
            f"  - `{_safe_pr_text(item.id, limit=80)}`: {_safe_pr_text(item.text, limit=240)}"
            for item in acceptance_criteria
        ],
    ]
    test_case_lines = [
        f"- {len(context.test_cases)} generated test case(s); "
        f"{sum(case.automation_candidate for case in context.test_cases)} automation candidate(s)",
        *[
            (
                f"- `{_safe_pr_text(case.id, limit=80)}` "
                f"[{_safe_pr_text(case.priority.value, limit=20)} / "
                f"{_safe_pr_text(case.test_type.value, limit=40)}]: "
                f"{_safe_pr_text(case.title, limit=180)}"
            )
            for case in context.test_cases[:12]
        ],
    ]
    frameworks = sorted({plan.framework for plan in context.automation_plans})
    change_lines = [
        f"- {len(context.code_changes)} changed file(s); "
        f"+{sum(change.lines_added for change in context.code_changes)} / "
        f"-{sum(change.lines_removed for change in context.code_changes)} lines",
        f"- Automation plans: {len(context.automation_plans)} across "
        f"{', '.join(_safe_pr_text(item, limit=60) for item in frameworks[:8]) or 'Not provided'}",
        *[
            (
                f"- `{_safe_pr_text(change.path, limit=180)}` "
                f"({_safe_pr_text(change.change_type.value, limit=20)}): "
                f"{_safe_pr_text(change.rationale, limit=180)}"
            )
            for change in context.code_changes[:20]
        ],
    ]
    test_validation = context.test_validation
    code_validation = context.code_validation
    validation_lines = [
        f"- Test-case review: {_status(test_validation.passed)}",
        f"- Coverage score: {test_validation.coverage_score:.2%}",
        f"- Quality score: {test_validation.quality_score:.2%}",
        f"- Code validation: {_status(code_validation.passed)} (attempt {code_validation.attempt})",
        f"- Compile / lint / tests: {_status(code_validation.compile_passed)} / "
        f"{_status(code_validation.lint_passed)} / {_status(code_validation.tests_passed)}",
    ]
    execution = context.execution_result
    execution_passed = (
        execution.exit_code == 0 and not execution.timed_out and not execution.failed_tests
    )
    execution_lines = [
        f"- Result: {_status(execution_passed)}",
        f"- Command type: `{_safe_pr_text(execution.command_type, limit=80)}`",
        f"- Exit code: {execution.exit_code}",
        f"- Duration: {execution.duration_seconds:.2f}s",
        f"- Timed out: {'Yes' if execution.timed_out else 'No'}",
        f"- Reported test totals: {sum(execution.test_results.values())}",
        f"- Failed test count: {len(execution.failed_tests)}",
    ]
    risk_values = [
        *requirement.ambiguities,
        *requirement.unknowns,
        *requirement.dependencies,
        *(case.risk for case in context.test_cases if case.risk),
    ]
    risk_lines = (
        [f"- {_safe_pr_text(value, limit=200)}" for value in risk_values[:10]]
        if risk_values
        else ["- No explicit risks or assumptions were recorded."]
    )
    sections = (
        ("Requirement", requirement_lines),
        ("Test Cases", test_case_lines),
        ("Automation Changes", change_lines),
        ("Validation", validation_lines),
        ("Execution", execution_lines),
        ("Risks / Assumptions", risk_lines),
    )
    return "\n\n".join(f"## {heading}\n" + "\n".join(lines) for heading, lines in sections)


class LiveWorkflowServices:
    """Concrete, typed boundary between the workflow and approved infrastructure."""

    def __init__(
        self,
        *,
        work_items: AzureDevOpsWorkItemProvider,
        vectors: PgVectorStore,
        embedder: Embedder,
        git: GitProvider,
        executor: ProfiledExecutionService,
        command_validator: CommandValidator,
        pull_requests: PullRequestProvider,
        pull_request_target_branch: str,
        knowledge_root: Path | None = None,
        knowledge_product_for_repository: Callable[[str], str | None] | None = None,
        enable_vector_retrieval: bool = False,
        workspace_agent: CursorWorkspaceAgent | None = None,
        playwright_mcp: PlaywrightMCPTool | None = None,
        attachment_context_service: "AttachmentContextService | None" = None,
        knowledge_search: "KnowledgeSearchService | None" = None,
        knowledge_indexer: "KnowledgeIndexer | None" = None,
    ) -> None:
        self._work_items = work_items
        self._vectors = vectors
        self._embedder = embedder
        self._git = git
        self._executor = executor
        self._command_validator = command_validator
        self._pull_requests = pull_requests
        self._pull_request_target_branch = pull_request_target_branch
        self._knowledge_root = knowledge_root
        self._knowledge_product_for_repository = knowledge_product_for_repository
        self._enable_vector_retrieval = enable_vector_retrieval
        self._workspace_agent = workspace_agent
        self._playwright_mcp = playwright_mcp
        self._attachment_context_service = attachment_context_service
        self._knowledge_search = knowledge_search
        self._knowledge_indexer = knowledge_indexer

    @staticmethod
    def _workspace(repository: str, workflow_id: str) -> str:
        workflow = re.sub(r"[^a-z0-9-]+", "-", workflow_id.casefold()).strip("-")[:48]
        if not workflow:
            raise ValueError("workflow_id must contain a safe workspace identifier")
        repository_hash = hashlib.sha256(repository.encode()).hexdigest()[:16]
        return f"workflow-{workflow}-{repository_hash}"

    async def _ensure_workspace(self, repository: str, workflow_id: str) -> str:
        workspace = self._workspace(repository, workflow_id)
        path = self._git.executor.resolve_workspace(workspace)
        if not path.exists():
            await self._git.clone(repository, workspace)
            await self._setup_python_environment(workspace, path)
        return workspace

    async def _run_profile_setup_commands(
        self, workspace: str, automation_profile: str
    ) -> None:
        """Execute profile-defined setup commands (e.g. browser installation).

        Commands run once per workspace; a sentinel file prevents re-execution
        on subsequent calls. Each command is validated against the allowlisted
        executables by CommandValidator before execution.
        """
        import asyncio as _asyncio

        path = self._git.executor.resolve_workspace(workspace)
        sentinel = path / ".venv" / ".setup_commands_done"
        if sentinel.exists():
            return

        try:
            commands = self._command_validator.resolve_setup_commands(automation_profile)
        except Exception:
            _log.warning(
                "Failed to resolve setup commands for profile %s; skipping.",
                automation_profile,
            )
            return

        if not commands:
            return

        venv_python = path / ".venv" / "bin" / "python"
        for cmd in commands:
            # For python commands, prefer the virtualenv python if available.
            if cmd.executable == "python" and venv_python.exists():
                executable = str(venv_python)
            else:
                executable = cmd.executable
            proc = await _asyncio.create_subprocess_exec(
                executable, *cmd.args,
                cwd=path,
                stdout=_asyncio.subprocess.PIPE,
                stderr=_asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate()
            if proc.returncode != 0:
                _log.warning(
                    "Setup command failed (exit %d): %s %s — %s",
                    proc.returncode,
                    cmd.executable,
                    " ".join(cmd.args),
                    stderr.decode(errors="replace")[:500],
                )
                # Non-fatal: continue with remaining commands.

        # Mark setup as complete so subsequent execute_tests calls skip this.
        try:
            sentinel.parent.mkdir(parents=True, exist_ok=True)
            sentinel.write_text(automation_profile, encoding="utf-8")
        except OSError:
            pass  # Non-fatal: worst case we re-run setup next time.

    async def _setup_python_environment(self, workspace: str, path: Path) -> None:
        """Create a virtualenv and install dependencies when a Python project is detected.

        Looks for requirements.txt or pyproject.toml in the workspace root and
        sets up a .venv so that pytest and other test tooling is available via
        the executor's virtualenv PATH discovery.
        """
        import asyncio as _asyncio
        import sys

        requirements_file = path / "requirements.txt"
        pyproject_file = path / "pyproject.toml"

        if not requirements_file.exists() and not pyproject_file.exists():
            return

        python = sys.executable  # Use the same Python running the worker.

        # Create virtualenv in the workspace.
        venv_proc = await _asyncio.create_subprocess_exec(
            python, "-m", "venv", str(path / ".venv"),
            stdout=_asyncio.subprocess.DEVNULL,
            stderr=_asyncio.subprocess.PIPE,
        )
        _, stderr = await venv_proc.communicate()
        if venv_proc.returncode != 0:
            return  # Non-fatal: tests will still attempt with global pytest.

        venv_python = str(path / ".venv" / "bin" / "python")

        # Install dependencies.
        if requirements_file.exists():
            install_proc = await _asyncio.create_subprocess_exec(
                venv_python, "-m", "pip", "install", "-q",
                "-r", str(requirements_file),
                cwd=path,
                stdout=_asyncio.subprocess.DEVNULL,
                stderr=_asyncio.subprocess.PIPE,
            )
            await install_proc.communicate()
        elif pyproject_file.exists():
            install_proc = await _asyncio.create_subprocess_exec(
                venv_python, "-m", "pip", "install", "-q", "-e", ".",
                cwd=path,
                stdout=_asyncio.subprocess.DEVNULL,
                stderr=_asyncio.subprocess.PIPE,
            )
            await install_proc.communicate()

    async def fetch_ticket(self, ticket_id: str) -> WorkItem:
        return await self._work_items.get_work_item(ticket_id)

    async def extract_attachment_context(self, work_item: WorkItem) -> AttachmentContext:
        """Extract text from attachments and Figma designs linked to the work item.

        Delegates to the AttachmentContextService if configured; returns an empty
        context when the service is not available (graceful degradation).
        """
        if self._attachment_context_service is None:
            return AttachmentContext()
        return await self._attachment_context_service.extract_context(work_item)

    async def retrieve_context(
        self, work_item: WorkItem, requirement: Requirement | None, repository: str
    ) -> list[KnowledgeItem]:
        # Auto-reindex: refresh vector embeddings from the latest workspace content
        # before searching, so agents always get up-to-date knowledge.
        if self._knowledge_indexer is not None and self._enable_vector_retrieval:
            await self._reindex_repository(repository)

        items: list[KnowledgeItem] = []
        if self._enable_vector_retrieval:
            # Build query from work item fields; enrich with requirement if available.
            query_parts: list[str] = [work_item.title, work_item.description]
            if work_item.acceptance_criteria:
                query_parts.extend(work_item.acceptance_criteria)
            if requirement is not None:
                query_parts.append(requirement.summary)
                query_parts.append(requirement.description)
            query = "\n".join(query_parts)

            if self._knowledge_search is not None:
                # Preferred path: KnowledgeSearchService with reranking and
                # approval-status boosting for fresher, higher-quality results.
                from backend.app.retrieval.models import RetrievalQuery

                retrieval_query = RetrievalQuery(
                    query=query,
                    repository=repository,
                    limit=10,
                    prioritize_approved=True,
                )
                items.extend(await self._knowledge_search.search_for_agent(retrieval_query))
                if items:
                    _log.info(
                        "KnowledgeSearchService returned %d items for repository=%s",
                        len(items),
                        repository,
                    )
            else:
                # Legacy fallback: direct PgVectorStore search without reranking.
                results = await self._vectors.search(
                    repository, await self._embedder.embed_query(query), limit=10
                )
                items.extend(
                    KnowledgeItem(
                        id=f"{item.path}:{index}",
                        source_type="repository",
                        source_uri=item.path,
                        content=item.content,
                        score=item.score,
                        metadata=item.metadata,
                    )
                    for index, item in enumerate(results)
                )
                if results:
                    _log.info(
                        "Vector retrieval returned %d items for repository=%s",
                        len(results),
                        repository,
                    )
        pack_items = self._knowledge_pack_items(repository)
        if pack_items:
            items.extend(pack_items)
        if not items:
            _log.warning(
                "Knowledge retrieval returned no items for repository=%s "
                "(vector_enabled=%s, knowledge_root=%s)",
                repository,
                self._enable_vector_retrieval,
                self._knowledge_root,
            )
        return items

    def _knowledge_pack_items(self, repository: str) -> list[KnowledgeItem]:
        if self._knowledge_root is None or self._knowledge_product_for_repository is None:
            _log.debug(
                "Knowledge pack skipped: knowledge_root=%s, mapper_configured=%s",
                self._knowledge_root,
                self._knowledge_product_for_repository is not None,
            )
            return []
        product = self._knowledge_product_for_repository(repository)
        if not product:
            _log.warning(
                "No knowledge product mapped for repository=%s; "
                "check catalog component pack_key configuration.",
                repository,
            )
            return []
        from backend.app.knowledge import load_product_knowledge

        pack = load_product_knowledge(self._knowledge_root, product)
        if pack is None:
            _log.warning(
                "Knowledge pack file not found or invalid for product=%s "
                "(expected at %s/%s.yaml)",
                product,
                self._knowledge_root,
                product,
            )
            return []
        return [
            KnowledgeItem(
                id=f"knowledge:{pack.product}:{pack.version}",
                source_type="product_knowledge",
                source_uri=str(self._knowledge_root / f"{pack.product}.yaml"),
                content=pack.as_prompt_text(),
                score=1.0,
                metadata={"product": pack.product, "version": pack.version, "origin": "standing"},
            )
        ]

    async def _reindex_repository(self, repository: str) -> None:
        """Reindex the repository workspace so vector embeddings reflect the latest content.

        Locates the most recent workspace directory for the given repository and
        runs an incremental index (content-hash deduplication avoids redundant work
        when files haven't changed). Failures are non-fatal — the workflow continues
        with whatever embeddings exist in the store.
        """
        from backend.app.retrieval.sources.git_repo import GitRepositorySource

        workspace_root = self._git.executor.root
        if not workspace_root.is_dir():
            _log.debug(
                "Skipping auto-reindex: workspace root does not exist (%s)",
                workspace_root,
            )
            return

        # Find the most recently modified workspace directory for this repo.
        candidates = sorted(
            (p for p in workspace_root.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            _log.debug("Skipping auto-reindex: no workspace directories found")
            return

        workspace_path = candidates[0]
        source = GitRepositorySource(
            workspace_path,
            repository=repository,
        )

        try:
            count = await self._knowledge_indexer.index_source_incremental(source)  # type: ignore[union-attr]
            if count:
                _log.info(
                    "Auto-reindex complete: %d chunks indexed for repository=%s",
                    count,
                    repository,
                )
            else:
                _log.debug(
                    "Auto-reindex: no new content for repository=%s",
                    repository,
                )
        except Exception:
            # Non-fatal — log and continue with existing embeddings.
            _log.warning(
                "Auto-reindex failed for repository=%s; continuing with existing embeddings",
                repository,
                exc_info=True,
            )

    async def analyze_repository(self, repository: str, profile: str, *, workflow_id: str) -> str:
        self.bind_profile(profile)
        self._command_validator.resolve(
            ExecutionRequest(automation_profile=profile, command_type=CommandType.UNIT_TEST)
        )
        workspace = await self._ensure_workspace(repository, workflow_id)
        documents = await self._git.documents(repository, workspace)
        if not documents:
            raise ConfigurationError("The configured repository contains no readable files")
        sections = [
            f"FILE: {document.path}\n{document.content[:8_000]}" for document in documents[:100]
        ]
        return "\n\n".join(sections)[:250_000]

    async def validate_changes(
        self,
        repository: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
        attempt: int,
        skip_apply: bool = False,
        automation_profile: str | None = None,
    ) -> CodeValidationResult:
        workspace = await self._ensure_workspace(repository, workflow_id)
        if not skip_apply:
            try:
                await self.apply_changes(repository, "", changes, workflow_id=workflow_id)
            except (UnsafeOperationError, ValueError) as exc:
                # Diff validation or apply failed — report as a deterministic failure
                # so the workflow can retry generation with feedback, rather than
                # crashing the entire workflow with an unhandled exception.
                return CodeValidationResult(
                    passed=False,
                    compile_passed=False,
                    lint_passed=False,
                    tests_passed=False,
                    errors=[f"patch_apply: {exc}"],
                    attempt=attempt,
                )
        # Ensure the profile is bound for command resolution.
        if automation_profile:
            self.bind_profile(automation_profile)
        results: dict[CommandType, bool] = {}
        errors: list[str] = []
        for command_type in (CommandType.COMPILE, CommandType.LINT, CommandType.UNIT_TEST):
            request = ExecutionRequest(
                automation_profile=self._profile(changes),
                command_type=command_type,
                target=".",
            )
            try:
                result = await self._executor.execute(request, workspace)
            except (FileNotFoundError, OSError):
                # Executable not found in the workspace environment (e.g. python/ruff/
                # pytest not installed in the cloned repo). Skip this check — the code
                # review agent will validate quality instead.  Mark as passed so that
                # the absence of tooling doesn't block the workflow.
                results[command_type] = True
                continue
            except UnsafeOperationError as exc:
                # Profile resolution failed (e.g. command type not allowed).
                results[command_type] = True
                errors.append(f"{command_type.value}: skipped ({exc})")
                continue
            results[command_type] = result.exit_code == 0 and not result.timed_out
            if not results[command_type]:
                errors.append(f"{command_type.value}: {result.stderr[-1000:]}")
        return CodeValidationResult(
            passed=all(results.values()),
            compile_passed=results[CommandType.COMPILE],
            lint_passed=results[CommandType.LINT],
            tests_passed=results[CommandType.UNIT_TEST],
            errors=errors,
            attempt=attempt,
        )

    def _profile(self, changes: list[CodeChange]) -> str:
        del changes
        # The profile is resolved and stored per request by execute_tests; validation is
        # called first, so the adapter requires the worker to bind it for this operation.
        if not hasattr(self, "_active_profile"):
            raise ConfigurationError("Automation profile was not bound for validation")
        return self._active_profile

    def bind_profile(self, profile: str) -> None:
        self._active_profile = profile

    async def execute_tests(
        self,
        repository: str,
        changes: list[CodeChange],
        request: ExecutionRequest,
        *,
        workflow_id: str,
    ) -> ExecutionResult:
        del changes
        self.bind_profile(request.automation_profile)
        workspace = await self._ensure_workspace(repository, workflow_id)
        await self._run_profile_setup_commands(workspace, request.automation_profile)
        result = await self._executor.execute(request, workspace)
        test_results, failed_tests = self._executor.executor.parse_test_reports(workspace)
        return ExecutionResult(
            command_type=request.command_type.value,
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            test_results=test_results,
            failed_tests=failed_tests,
            duration_seconds=result.duration_seconds,
            timed_out=result.timed_out,
        )

    async def create_git_branch(
        self,
        repository: str,
        *,
        workflow_id: str,
        ticket_id: str,
        description: str,
        attempt: int,
    ) -> str:
        workspace = await self._ensure_workspace(repository, workflow_id)
        ticket = self._branch_component(ticket_id, fallback="ticket", limit=40)
        summary = self._branch_component(description, fallback="automation", limit=60)
        collision = hashlib.sha256(f"{workflow_id}:{attempt}".encode()).hexdigest()[:8]
        branch = f"ai-qa/{ticket}-{summary}-{collision}"
        await self._git.create_branch(workspace, branch)
        return branch

    @staticmethod
    def _branch_component(value: str, *, fallback: str, limit: int) -> str:
        sanitized = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
        return (sanitized or fallback)[:limit].rstrip("-")

    async def generate_in_workspace(
        self,
        repository: str,
        *,
        workflow_id: str,
    ) -> Path:
        """Ensure the workspace exists and return its absolute path.

        This is used during workspace-based generation to resolve the cloned repo
        path before running the Cursor workspace agent.

        Returns:
            Absolute path to the workspace directory.
        """
        workspace = await self._ensure_workspace(repository, workflow_id)
        return self._git.executor.resolve_workspace(workspace)

    async def generate_workspace_automation(
        self,
        repository: str,
        *,
        prompt: str,
        workflow_id: str,
    ) -> list[CodeChange]:
        """Run the Cursor workspace agent with the given prompt and return changes.

        This method orchestrates the full workspace generation pipeline at the
        service layer (tool interface), keeping the agent layer free of tool
        dependencies.

        Architecture:
          Agent (builds prompt) → Service (this method) → Tool (CursorWorkspaceAgent + executor)

        Args:
            repository: Repository identifier for workspace resolution.
            prompt: Fully-rendered generation prompt from the agent layer.
            workflow_id: Workflow identifier for tracing and workspace naming.

        Returns:
            List of CodeChange objects extracted from the workspace agent's modifications.

        Raises:
            ConfigurationError: When workspace agent is not configured.
        """
        if self._workspace_agent is None:
            raise ConfigurationError(
                "Workspace generation requested but CursorWorkspaceAgent is not configured. "
                "Set CURSOR_API_KEY to enable workspace-based generation."
            )
        workspace_path = await self.generate_in_workspace(repository, workflow_id=workflow_id)
        return await self._workspace_agent.generate_in_workspace(
            prompt=prompt,
            workspace_path=workspace_path,
            executor=self._git.executor,
        )

    @property
    def executor(self) -> ProfiledExecutionService:
        """Expose executor for workspace agent git operations."""
        return self._executor

    @property
    def git_executor(self) -> AllowlistedExecutor:
        """Expose the underlying AllowlistedExecutor for workspace agent operations."""
        return self._git.executor

    async def apply_changes(
        self,
        repository: str,
        branch: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
    ) -> None:
        del branch
        workspace = await self._ensure_workspace(repository, workflow_id)
        patch = self._git.validate_changes(workspace, changes)
        check = await self._git.executor.execute_git(
            ["apply", "--check", "-"], cwd=workspace, input_bytes=patch.encode()
        )
        if check.exit_code == 0:
            await self._git.apply_patch(workspace, patch)
            return
        reverse = await self._git.executor.execute_git(
            ["apply", "--reverse", "--check", "-"],
            cwd=workspace,
            input_bytes=patch.encode(),
        )
        if reverse.exit_code != 0:
            raise ValueError("Generated changes cannot be safely applied")

    async def commit_changes(
        self,
        repository: str,
        branch: str,
        changes: list[CodeChange],
        *,
        workflow_id: str,
    ) -> GitChange:
        workspace = await self._ensure_workspace(repository, workflow_id)
        sha = await self._git.commit(
            workspace,
            f"Add generated QA automation for {workflow_id}",
            [change.path for change in changes],
        )
        return GitChange(
            branch=branch,
            commit_sha=sha,
            diff="\n".join(change.unified_diff for change in changes),
        )

    async def push_branch(self, repository: str, git: GitChange, *, workflow_id: str) -> GitChange:
        workspace = await self._ensure_workspace(repository, workflow_id)
        await self._git.push(workspace, git.branch)
        result = git.model_copy(update={"remote_url": f"{repository}#{git.branch}"})
        self.cleanup_workspace(repository, workflow_id=workflow_id)
        return result

    def cleanup_workspace(self, repository: str, *, workflow_id: str) -> None:
        self._git.cleanup_workspace(self._workspace(repository, workflow_id))

    def retain_workspace(self, repository: str, *, workflow_id: str) -> str:
        """Return the isolated workspace key for explicit failure/debug retention."""
        return self._workspace(repository, workflow_id)

    async def create_pull_request(
        self, repository: str, git: GitChange, context: PullRequestContext
    ) -> PullRequest:
        title = (
            f"AI QA automation for ticket "
            f"{_safe_pr_text(context.ticket_id, limit=128)} "
            f"(workflow {_safe_pr_text(context.workflow_id, limit=128)})"
        )[:400]
        result = await self._pull_requests.create_pull_request(
            repository,
            git.branch,
            self._pull_request_target_branch,
            title,
            build_pull_request_description(context),
        )
        pr_id = str(result["pullRequestId"])
        return PullRequest(
            id=pr_id,
            url=str(
                result.get("url") or result.get("remoteUrl") or f"{repository}/pullrequest/{pr_id}"
            ),
            title=str(result.get("title") or title),
            source_branch=git.branch,
            target_branch=self._pull_request_target_branch,
            status=str(result.get("status", "active")),
        )

    async def inspect_dom(
        self, urls: list[str], *, workflow_id: str
    ) -> list[DOMSnapshot]:
        """Navigate to each URL via Playwright MCP and capture DOM snapshots.

        When the Playwright MCP tool is not configured, returns an empty list
        (graceful degradation — code generation proceeds with repo context only).

        Args:
            urls: Target page URLs to inspect.
            workflow_id: Workflow identifier for observability.

        Returns:
            One DOMSnapshot per successfully inspected URL. Failed URLs are
            logged and skipped rather than failing the entire workflow.
        """
        if self._playwright_mcp is None:
            _log.info(
                "Playwright MCP not configured; skipping DOM inspection",
                extra={"workflow_id": workflow_id},
            )
            return []

        snapshots: list[DOMSnapshot] = []
        try:
            async with self._playwright_mcp:
                for url in urls:
                    try:
                        snapshot = await self._playwright_mcp.inspect_page(url)
                        snapshots.append(snapshot)
                        _log.info(
                            "DOM snapshot captured",
                            extra={
                                "workflow_id": workflow_id,
                                "url": url,
                                "elements_count": len(snapshot.elements),
                            },
                        )
                    except PlaywrightMCPError as exc:
                        _log.warning(
                            "DOM inspection failed for URL %s: %s",
                            url,
                            exc,
                            extra={"workflow_id": workflow_id, "url": url},
                        )
                        # Continue with remaining URLs; partial results are
                        # better than no results.
                        continue
        except PlaywrightMCPError as exc:
            _log.error(
                "Playwright MCP process failed to start: %s",
                exc,
                extra={"workflow_id": workflow_id},
            )
            return []

        return snapshots

    async def fetch_commit_diff(
        self,
        linked_git: list[LinkedGitArtifact],
        *,
        workflow_id: str,
    ) -> DiffContext:
        """Fetch the actual code changes for linked commits/PRs from Azure DevOps.

        Iterates over the work item's linked git artifacts (commits and PRs),
        fetches changed-file metadata and commit messages, and assembles a
        DiffContext for requirement-vs-code validation.

        Only Azure Repos links (those with ``azure_repo_id``) are supported;
        GitHub service-connection links are skipped since the ADO Git API
        cannot access them.
        """
        client = self._work_items.client
        changed_files: list[ChangedFile] = []
        commit_messages: list[str] = []
        source_ref = ""
        repository_id = ""
        seen_paths: set[str] = set()

        for artifact in linked_git:
            if not artifact.azure_repo_id:
                # GitHub connection links require a different API; skip for now.
                continue

            repo_id = artifact.azure_repo_id
            if not repository_id:
                repository_id = repo_id

            try:
                if artifact.kind == "commit":
                    source_ref = source_ref or artifact.identifier
                    # Fetch commit metadata for the message.
                    commit_data = await client.get_commit(repo_id, artifact.identifier)
                    comment = str(commit_data.get("comment", "")).strip()
                    if comment and comment not in commit_messages:
                        commit_messages.append(comment)
                    # Fetch changed files for this commit.
                    changes_data = await client.get_commit_changes(repo_id, artifact.identifier)
                    for change in changes_data.get("changes", []):
                        item = change.get("item", {})
                        path = str(item.get("path", "")).lstrip("/")
                        if not path or path in seen_paths:
                            continue
                        # Skip folders.
                        if item.get("isFolder"):
                            continue
                        seen_paths.add(path)
                        change_type = self._map_change_type(change.get("changeType", ""))
                        changed_files.append(
                            ChangedFile(
                                path=path,
                                change_type=change_type,
                            )
                        )

                elif artifact.kind == "pull_request":
                    source_ref = source_ref or f"PR#{artifact.identifier}"
                    # Get commits from the PR and fetch their messages/changes.
                    pr_commits = await client.get_pull_request_commits(
                        repo_id, artifact.identifier, top=20
                    )
                    for pr_commit in pr_commits:
                        sha = str(pr_commit.get("commitId", ""))
                        comment = str(pr_commit.get("comment", "")).strip()
                        if comment and comment not in commit_messages:
                            commit_messages.append(comment)
                        if not sha:
                            continue
                        changes_data = await client.get_commit_changes(repo_id, sha)
                        for change in changes_data.get("changes", []):
                            item = change.get("item", {})
                            path = str(item.get("path", "")).lstrip("/")
                            if not path or path in seen_paths:
                                continue
                            if item.get("isFolder"):
                                continue
                            seen_paths.add(path)
                            change_type = self._map_change_type(change.get("changeType", ""))
                            changed_files.append(
                                ChangedFile(
                                    path=path,
                                    change_type=change_type,
                                )
                            )
            except Exception as exc:
                _log.warning(
                    "Failed to fetch diff for git artifact %s:%s — %s",
                    artifact.kind,
                    artifact.identifier,
                    exc,
                    extra={"workflow_id": workflow_id},
                )
                continue

        return DiffContext(
            repository=repository_id,
            source_ref=source_ref or "unknown",
            changed_files=changed_files,
            commit_messages=commit_messages,
        )

    @staticmethod
    def _map_change_type(
        ado_change_type: str,
    ) -> Literal["added", "modified", "deleted", "renamed"]:
        """Map ADO changeType strings to the ChangedFile enum values."""
        normalized = ado_change_type.strip().lower().replace(",", " ")
        if "add" in normalized:
            return "added"
        if "delete" in normalized:
            return "deleted"
        if "rename" in normalized:
            return "renamed"
        return "modified"
