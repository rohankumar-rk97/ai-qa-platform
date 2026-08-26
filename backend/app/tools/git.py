import ast
import re
import shutil
from pathlib import Path, PurePosixPath

from backend.app.core.constants import PROTECTED_BRANCHES
from backend.app.core.exceptions import IntegrationError, UnsafeOperationError
from backend.app.models.automation import ChangeType, CodeChange
from backend.app.retrieval.contracts import RepositoryDocument
from backend.app.tools.execution import AllowlistedExecutor, CommandResult

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_INDEXED_SUFFIXES = frozenset(
    {".java", ".py", ".js", ".ts", ".json", ".yaml", ".yml", ".xml", ".md"}
)
_IGNORED_PARTS = frozenset(
    {".git", "node_modules", "target", "build", "dist", "venv", ".venv", "__pycache__"}
)
_DENIED_PATH_PARTS = frozenset({".git", ".env", ".aws", ".ssh", "secrets", "credentials"})
_DENIED_FILENAMES = frozenset(
    {
        ".env",
        ".env.local",
        "credentials.json",
        "secrets.json",
        "id_rsa",
        "id_ed25519",
    }
)
_MAX_PATCH_BYTES = 5_000_000
_MAX_PATCH_FILE_BYTES = 1_000_000
_MAX_INDEX_FILE_BYTES = 2_000_000
_DIFF_HEADER = re.compile(r"^diff --git a/(.+) b/(.+)$", re.MULTILINE)


class GitProvider:
    def __init__(
        self,
        executor: AllowlistedExecutor,
        allowed_repositories: list[str],
        *,
        local_repos_path: Path | None = None,
    ) -> None:
        self.executor = executor
        self.allowed = frozenset(item.casefold() for item in allowed_repositories)
        self._local_repos_path = local_repos_path

    def validate_repository(self, repository: str) -> None:
        if not self.allowed or repository.casefold() not in self.allowed:
            raise UnsafeOperationError("Repository is not allowlisted")

    @staticmethod
    def validate_branch(branch: str, *, allow_protected: bool = False) -> None:
        if not _SAFE_NAME.fullmatch(branch) or ".." in branch or branch.endswith(("/", ".")):
            raise UnsafeOperationError("Invalid branch name")
        leaf = branch.rsplit("/", 1)[-1].casefold()
        if not allow_protected and leaf in PROTECTED_BRANCHES:
            raise UnsafeOperationError("Direct changes to protected branches are forbidden")

    async def clone(self, repository: str, destination: str, revision: str = "HEAD") -> Path:
        self.validate_repository(repository)
        target = self.executor.resolve_workspace(destination)
        if target.exists():
            raise UnsafeOperationError("Clone destination already exists")
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        relative_parent = parent.relative_to(self.executor.root)
        clone_source = self._resolve_clone_source(repository)

        # If the local source is a directory without commits (uninitialized or empty
        # git repo), copy the working tree and initialize a git repo with an initial
        # commit so that downstream git operations (diff, checkout, clean) work.
        if self._is_local_no_commits(clone_source):
            shutil.copytree(
                clone_source,
                target,
                ignore=shutil.ignore_patterns(".git"),
                dirs_exist_ok=False,
            )
            await self._init_local_workspace(target)
            return target

        result = await self.executor.execute_git(
            ["clone", "--no-checkout", "--", clone_source, target.name],
            cwd=relative_parent,
        )
        if result.exit_code != 0:
            raise IntegrationError(f"Git clone failed: {result.stderr[-1000:]}")
        checkout = await self.executor.execute_git(
            ["checkout", "--detach", revision], cwd=target.relative_to(self.executor.root)
        )
        if checkout.exit_code != 0:
            raise IntegrationError(f"Git checkout failed: {checkout.stderr[-1000:]}")
        return target

    @staticmethod
    def _is_local_no_commits(source: str) -> bool:
        """Return True when *source* is a local directory that has no git commits.

        This covers two cases:
        - The directory is not a git repository at all (no .git).
        - The directory has a .git but the current branch has no commits yet.
        """
        source_path = Path(source)
        if not source_path.is_dir():
            return False
        git_dir = source_path / ".git"
        if not git_dir.exists():
            # Not a git repo at all — treat as local-only directory.
            return True
        # Has .git but may have zero commits. Check if HEAD can be resolved
        # by looking for packed-refs or objects in the refs directory.
        head_file = git_dir / "HEAD"
        if not head_file.is_file():
            return True
        head_content = head_file.read_text().strip()
        if head_content.startswith("ref: "):
            ref_path = git_dir / head_content[5:]
            # If the ref file doesn't exist, there are no commits on that branch.
            if not ref_path.is_file():
                # Also check packed-refs as a fallback.
                packed_refs = git_dir / "packed-refs"
                if packed_refs.is_file():
                    ref_name = head_content[5:]
                    return ref_name not in packed_refs.read_text()
                return True
        return False

    async def _init_local_workspace(self, target: Path) -> None:
        """Initialize a git repo with an initial commit in a copied local workspace.

        This allows downstream git operations (diff HEAD, checkout, clean, ls-files)
        to work properly against a baseline snapshot of the copied files.
        """
        cwd = target.relative_to(self.executor.root)
        await self.executor.execute_git(["init"], cwd=cwd)
        await self.executor.execute_git(
            ["config", "user.email", "ai-qa-platform@local"], cwd=cwd
        )
        await self.executor.execute_git(
            ["config", "user.name", "AI QA Platform"], cwd=cwd
        )
        await self.executor.execute_git(["add", "."], cwd=cwd)
        await self.executor.execute_git(
            ["commit", "-m", "Initial snapshot from local repository", "--allow-empty"],
            cwd=cwd,
        )

    def _resolve_clone_source(self, repository: str) -> str:
        """Resolve a short repository name to a clone-able source.

        If a local repos path is configured and contains the repo, use the local
        path (fast, no network). Otherwise pass the name through as-is (requires
        the name to be a valid git clone URL or accessible path).
        """
        if self._local_repos_path:
            # Try the repo name after the slash (e.g. "TTL-QA/tbo-playwright-automation"
            # → "tbo-playwright-automation").
            repo_name = repository.rsplit("/", 1)[-1] if "/" in repository else repository
            local_path = self._local_repos_path / repo_name
            if local_path.is_dir():
                return str(local_path)
        return repository

    async def create_branch(self, workspace: str, branch: str) -> None:
        self.validate_branch(branch)
        result = await self.executor.execute_git(["switch", "-c", branch], cwd=workspace)
        if result.exit_code != 0:
            raise IntegrationError(f"Git branch creation failed: {result.stderr[-1000:]}")

    async def apply_patch(self, workspace: str, patch: str) -> None:
        if not patch or len(patch.encode()) > _MAX_PATCH_BYTES:
            raise UnsafeOperationError("Generated patch is empty or too large")
        result = await self.executor.execute_git(
            ["apply", "--whitespace=error", "-"], cwd=workspace, input_bytes=patch.encode()
        )
        if result.exit_code != 0:
            raise IntegrationError(f"Git patch application failed: {result.stderr[-1000:]}")

    def validate_changes(self, workspace: str, changes: list[CodeChange]) -> str:
        if not changes or len(changes) > 200:
            raise UnsafeOperationError("Generated changes are empty or exceed the file limit")
        patches: list[str] = []
        declared: set[str] = set()
        root = self.executor.resolve_workspace(workspace)
        for change in changes:
            path = self._validate_repository_path(change.path)
            if path in declared:
                raise UnsafeOperationError("A generated file may only be declared once")
            declared.add(path)
            # Normalize: prepend diff --git header if the LLM omitted it.
            diff_text = self._ensure_diff_header(change.unified_diff, path, change.change_type)
            patch_bytes = diff_text.encode()
            if not patch_bytes or len(patch_bytes) > _MAX_PATCH_FILE_BYTES:
                raise UnsafeOperationError("Generated file patch is empty or too large")
            normalized_change = CodeChange(
                path=change.path,
                change_type=change.change_type,
                unified_diff=diff_text,
                rationale=change.rationale,
                lines_added=change.lines_added,
                lines_removed=change.lines_removed,
            )
            self._validate_unified_diff(normalized_change, path)
            candidate = root / Path(*PurePosixPath(path).parts)
            self._reject_symlink_path(root, candidate)
            patches.append(diff_text)
        patch = "\n".join(patches)
        if len(patch.encode()) > _MAX_PATCH_BYTES:
            raise UnsafeOperationError("Combined generated patch exceeds the size limit")
        return patch

    @staticmethod
    def _ensure_diff_header(diff_text: str, path: str, change_type: "ChangeType") -> str:
        """Prepend a 'diff --git' header if the LLM-generated diff omits it.

        LLMs commonly produce diffs starting with '--- a/path' without the
        leading 'diff --git a/path b/path' line that git expects.
        """
        if _DIFF_HEADER.search(diff_text):
            return diff_text
        # Build the header based on change type.
        if change_type is ChangeType.CREATE:
            header = f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
        elif change_type is ChangeType.DELETE:
            header = f"diff --git a/{path} b/{path}\ndeleted file mode 100644\n"
        else:
            header = f"diff --git a/{path} b/{path}\n"
        return header + diff_text

    @staticmethod
    def _validate_repository_path(value: str) -> str:
        path = PurePosixPath(value)
        if (
            not value
            or "\x00" in value
            or "\\" in value
            or path.is_absolute()
            or ".." in path.parts
            or value.startswith("-")
        ):
            raise UnsafeOperationError("Patch paths must be repository-relative")
        folded_parts = {part.casefold() for part in path.parts}
        if folded_parts & _DENIED_PATH_PARTS or path.name.casefold() in _DENIED_FILENAMES:
            raise UnsafeOperationError("Patch targets a protected configuration or secret path")
        return str(path)

    @classmethod
    def _validate_unified_diff(cls, change: CodeChange, declared_path: str) -> None:
        text = change.unified_diff
        if "\x00" in text or "GIT binary patch" in text or "Binary files " in text:
            raise UnsafeOperationError("Binary patches are forbidden")
        if re.search(r"^(rename|copy) (from|to) ", text, flags=re.MULTILINE):
            raise UnsafeOperationError("Renames and copies are forbidden")
        if re.search(r"^(old|new) mode 120000$", text, flags=re.MULTILINE):
            raise UnsafeOperationError("Symlink patches are forbidden")
        headers = _DIFF_HEADER.findall(text)
        if len(headers) != 1:
            raise UnsafeOperationError("Each CodeChange must contain exactly one file diff")
        old_header, new_header = headers[0]
        if cls._validate_repository_path(old_header) != declared_path:
            raise UnsafeOperationError("Patch modifies a file other than its declared path")
        if cls._validate_repository_path(new_header) != declared_path:
            raise UnsafeOperationError("Patch modifies a file other than its declared path")
        old_paths = re.findall(r"^--- (.+?)(?:\t.*)?$", text, flags=re.MULTILINE)
        new_paths = re.findall(r"^\+\+\+ (.+?)(?:\t.*)?$", text, flags=re.MULTILINE)
        if len(old_paths) != 1 or len(new_paths) != 1:
            raise UnsafeOperationError("Patch must contain one old and one new path header")
        old_path = old_paths[0]
        new_path = new_paths[0]
        expected_old = (
            "/dev/null" if change.change_type is ChangeType.CREATE else f"a/{declared_path}"
        )
        expected_new = (
            "/dev/null" if change.change_type is ChangeType.DELETE else f"b/{declared_path}"
        )
        if old_path != expected_old or new_path != expected_new:
            raise UnsafeOperationError("Patch headers do not match the declared change type")
        if change.change_type is ChangeType.CREATE and "new file mode " not in text:
            raise UnsafeOperationError("Create patches must declare a new file")
        if change.change_type is ChangeType.DELETE and "deleted file mode " not in text:
            raise UnsafeOperationError("Delete patches must declare a deleted file")
        if change.change_type is ChangeType.MODIFY and (
            "new file mode " in text or "deleted file mode " in text
        ):
            raise UnsafeOperationError("Modify patches cannot create or delete files")

    @staticmethod
    def _reject_symlink_path(root: Path, candidate: Path) -> None:
        current = candidate
        while current != root:
            if current.is_symlink():
                raise UnsafeOperationError("Patch paths cannot contain symlinks")
            current = current.parent

    async def push(self, workspace: str, branch: str) -> None:
        self.validate_branch(branch)
        await self._checked(workspace, ["push", "--set-upstream", "origin", branch], "Git push")

    async def commit(self, workspace: str, message: str, paths: list[str]) -> str:
        if not message.strip() or len(message) > 500 or "\x00" in message:
            raise ValueError("Invalid commit message")
        if not paths or len(paths) > 200:
            raise ValueError("Explicit commit paths are required")
        validated_paths: list[str] = []
        for value in paths:
            path = PurePosixPath(value)
            if path.is_absolute() or ".." in path.parts or value.startswith("-"):
                raise UnsafeOperationError("Commit paths must be repository-relative")
            validated_paths.append(str(path))
        branch = await self.executor.execute_git(["branch", "--show-current"], cwd=workspace)
        self.validate_branch(branch.stdout.strip())
        existing = await self._checked(
            workspace, ["diff", "--cached", "--name-only", "-z"], "Git staged-file check"
        )
        if existing.stdout:
            raise UnsafeOperationError("Workspace already contains staged changes")
        await self._checked(workspace, ["add", "--", *validated_paths], "Git add")
        await self._checked(
            workspace, ["commit", "-m", message, "--", *validated_paths], "Git commit"
        )
        sha = await self._checked(workspace, ["rev-parse", "HEAD"], "Git rev-parse")
        return sha.stdout.strip()

    async def diff(self, workspace: str) -> str:
        return (await self._checked(workspace, ["diff", "--no-ext-diff"], "Git diff")).stdout

    async def documents(
        self, repository: str, workspace_name: str, revision: str = "HEAD"
    ) -> list[RepositoryDocument]:
        self.validate_repository(repository)
        workspace = self.executor.resolve_workspace(workspace_name)
        if not workspace.exists():
            await self.clone(repository, workspace_name, revision)

        # If the workspace is not a git repo (local copy), walk the filesystem directly.
        if not (workspace / ".git").exists():
            return self._walk_documents(workspace)

        result = await self._checked(workspace_name, ["ls-files", "-z"], "Git ls-files")
        documents: list[RepositoryDocument] = []
        for name in result.stdout.split("\x00"):
            if not name:
                continue
            relative = PurePosixPath(name)
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or relative.suffix.casefold() not in _INDEXED_SUFFIXES
                or any(part.casefold() in _IGNORED_PARTS for part in relative.parts)
            ):
                continue
            unresolved = workspace / Path(*relative.parts)
            if unresolved.is_symlink():
                continue
            path = unresolved.resolve()
            if not path.is_relative_to(workspace) or not path.is_file():
                continue
            try:
                if path.stat().st_size > _MAX_INDEX_FILE_BYTES:
                    continue
                raw = path.read_bytes()
                if b"\x00" in raw:
                    continue
                content = raw.decode("utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            documents.append(
                RepositoryDocument(
                    path=name,
                    content=content,
                    metadata=self._source_metadata(relative, content),
                )
            )

        # Fallback: if git ls-files returned nothing (e.g. no commits yet), walk FS.
        if not documents:
            documents = self._walk_documents(workspace)

        return documents

    def _walk_documents(self, workspace: Path) -> list["RepositoryDocument"]:
        """Walk the filesystem to collect documents when git is unavailable."""
        documents: list[RepositoryDocument] = []
        for file_path in workspace.rglob("*"):
            if not file_path.is_file() or file_path.is_symlink():
                continue
            relative = PurePosixPath(file_path.relative_to(workspace))
            if (
                relative.suffix.casefold() not in _INDEXED_SUFFIXES
                or any(part.casefold() in _IGNORED_PARTS for part in relative.parts)
            ):
                continue
            resolved = file_path.resolve()
            if not resolved.is_relative_to(workspace):
                continue
            try:
                if resolved.stat().st_size > _MAX_INDEX_FILE_BYTES:
                    continue
                raw = resolved.read_bytes()
                if b"\x00" in raw:
                    continue
                content = raw.decode("utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            documents.append(
                RepositoryDocument(
                    path=str(relative),
                    content=content,
                    metadata=self._source_metadata(relative, content),
                )
            )
        return documents

    @staticmethod
    def _source_metadata(path: PurePosixPath, content: str) -> dict[str, object]:
        suffix = path.suffix.casefold()
        language = {
            ".java": "java",
            ".py": "python",
            ".js": "javascript",
            ".ts": "typescript",
            ".json": "json",
            ".yaml": "yaml",
            ".yml": "yaml",
            ".xml": "xml",
            ".md": "markdown",
        }[suffix]
        metadata: dict[str, object] = {"language": language, "module": str(path.parent)}
        if suffix == ".py":
            try:
                tree = ast.parse(content)
            except SyntaxError:
                return metadata
            metadata["classes"] = [
                node.name for node in tree.body if isinstance(node, ast.ClassDef)
            ][:100]
            metadata["methods"] = [
                node.name
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ][:200]
            metadata["imports"] = [
                node.names[0].name if isinstance(node, ast.Import) else (node.module or "")
                for node in tree.body
                if isinstance(node, (ast.Import, ast.ImportFrom)) and node.names
            ][:200]
        elif suffix == ".java":
            metadata["classes"] = re.findall(
                r"\b(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)", content
            )[:100]
            metadata["methods"] = re.findall(
                r"(?m)^\s*(?:public|protected|private|static|final|abstract|synchronized|native|\s)+"
                r"[\w<>\[\], ?$.]+\s+([A-Za-z_$][\w$]*)\s*\(",
                content,
            )[:200]
            metadata["imports"] = re.findall(r"(?m)^\s*import\s+([\w.*]+)\s*;", content)[:200]
        elif suffix in {".js", ".ts"}:
            metadata["classes"] = re.findall(r"\bclass\s+([A-Za-z_$][\w$]*)", content)[:100]
            metadata["methods"] = re.findall(
                r"\b(?:function\s+|(?:const|let|var)\s+)([A-Za-z_$][\w$]*)", content
            )[:200]
            metadata["imports"] = re.findall(
                r"""(?m)^\s*import\b.*?\bfrom\s+["']([^"']+)["']""", content
            )[:200]
        return metadata

    def cleanup_workspace(self, workspace: str) -> None:
        path = self.executor.resolve_workspace(workspace)
        if path.exists():
            shutil.rmtree(path)

    async def _checked(self, workspace: str, args: list[str], operation: str) -> CommandResult:
        result = await self.executor.execute_git(args, cwd=workspace)
        if result.exit_code != 0:
            raise IntegrationError(f"{operation} failed: {result.stderr[-1000:]}")
        return result
