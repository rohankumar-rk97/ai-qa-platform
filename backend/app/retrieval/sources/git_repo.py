"""Git repository knowledge source — loads documents from a cloned workspace.

This is the primary source for Phase 2 (repository-aware knowledge):
  - Existing test cases
  - Automation code (page objects, utilities, fixtures, API clients)
  - Configuration files
  - CI/CD configuration

The source reads from an already-cloned repository on the local filesystem
(managed by the workspace system). It does not perform git operations itself —
that responsibility belongs to the tools layer.

Supports incremental loading via git commit hash comparison.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

from backend.app.retrieval.models import (
    ApprovalStatus,
    KnowledgeDocument,
    KnowledgeMetadata,
    KnowledgeType,
)

_log = logging.getLogger(__name__)

# File patterns that indicate test files
_TEST_FILE_PATTERNS: frozenset[str] = frozenset({
    "test_", "_test.", ".spec.", ".test.", "_spec.",
})

# File patterns that indicate automation framework infrastructure
_FRAMEWORK_FILE_PATTERNS: frozenset[str] = frozenset({
    "conftest", "fixtures", "base_page", "base_test",
    "page_object", "api_client", "helper", "utils",
    "setup", "teardown",
})

# Source code extensions to index from automation repositories
_CODE_EXTENSIONS: frozenset[str] = frozenset({
    ".py", ".ts", ".js", ".tsx", ".jsx",
    ".java", ".cs", ".rb", ".go",
})

# Configuration extensions
_CONFIG_EXTENSIONS: frozenset[str] = frozenset({
    ".yaml", ".yml", ".json", ".toml", ".ini", ".cfg",
    ".env.example",
})

# Documentation extensions
_DOC_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".rst", ".txt",
})

# Directories to always exclude
_EXCLUDED_DIRS: frozenset[str] = frozenset({
    ".git", "__pycache__", ".venv", "venv", "node_modules",
    ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "dist", "build", ".tox", ".nox", "coverage",
    "htmlcov", ".coverage", "allure-results", "allure-report",
    ".idea", ".vscode",
})


class GitRepositorySource:
    """Loads knowledge documents from a cloned git repository workspace.

    Designed for Phase 2: indexing approved automation code, test cases,
    page objects, utilities, fixtures, and configuration from an existing
    automation repository.

    The source classifies files by their role in the automation framework:
      - Test files → TEST_CASE
      - Framework infrastructure → AUTOMATION_CODE
      - Config files → AUTOMATION_CODE (with appropriate tags)
      - Documentation → PRODUCT_DOCUMENTATION

    Args:
        workspace_path: Path to the cloned repository root.
        repository: Repository name/identifier for metadata.
        branch: Branch name (default: "main").
        project: Project name for metadata.
        framework: Automation framework (e.g., "playwright", "pytest").
        product: Product/module tag.
        approval_status: Default approval status (approved code from main branch).
        max_file_size: Maximum file size in bytes to index.
        include_docs: Whether to include documentation files.
        include_config: Whether to include configuration files.
    """

    def __init__(
        self,
        workspace_path: Path,
        *,
        repository: str,
        branch: str = "main",
        project: str | None = None,
        framework: str | None = None,
        product: str | None = None,
        approval_status: ApprovalStatus = ApprovalStatus.APPROVED,
        max_file_size: int = 256_000,
        include_docs: bool = True,
        include_config: bool = True,
    ) -> None:
        if not workspace_path.is_dir():
            raise ValueError(f"Workspace path does not exist: {workspace_path}")
        self._workspace = workspace_path.resolve()
        self._repository = repository
        self._branch = branch
        self._project = project
        self._framework = framework
        self._product = product
        self._approval_status = approval_status
        self._max_file_size = max_file_size
        self._include_docs = include_docs
        self._include_config = include_config

    @property
    def source_id(self) -> str:
        """Unique identifier for this source."""
        return f"git_repo:{self._repository}@{self._branch}"

    async def load(self) -> list[KnowledgeDocument]:
        """Load all indexable documents from the repository.

        Returns:
            List of KnowledgeDocument instances classified by their role
            in the automation framework.
        """
        documents: list[KnowledgeDocument] = []
        allowed_extensions = self._allowed_extensions()

        for file_path in self._iter_files(allowed_extensions):
            doc = self._load_file(file_path)
            if doc is not None:
                documents.append(doc)

        _log.info(
            "git_repo_source.loaded",
            extra={
                "repository": self._repository,
                "branch": self._branch,
                "document_count": len(documents),
                "workspace": str(self._workspace),
            },
        )
        return documents

    async def load_incremental(self, since_hash: str | None = None) -> list[KnowledgeDocument]:
        """Load documents that changed since a given git commit.

        For now, performs a full load — the indexer's content_hash deduplication
        ensures only genuinely changed content is re-embedded. A future
        enhancement could use ``git diff --name-only`` to scope the scan.

        Args:
            since_hash: Git commit hash from the last successful index.
                        Currently unused (full scan performed).

        Returns:
            All documents (deduplication at indexer level).
        """
        # TODO: Use git diff --name-only <since_hash>..HEAD to filter files
        # For now, full scan with content_hash deduplication at indexer level.
        if since_hash:
            _log.debug(
                "git_repo_source.incremental_hint",
                extra={
                    "repository": self._repository,
                    "since_hash": since_hash,
                    "note": "Full scan performed; deduplication at indexer level.",
                },
            )
        return await self.load()

    def _allowed_extensions(self) -> frozenset[str]:
        """Build the set of allowed file extensions based on configuration."""
        extensions = set(_CODE_EXTENSIONS)
        if self._include_config:
            extensions.update(_CONFIG_EXTENSIONS)
        if self._include_docs:
            extensions.update(_DOC_EXTENSIONS)
        return frozenset(extensions)

    def _iter_files(self, extensions: frozenset[str]) -> list[Path]:
        """Recursively iterate indexable files in the workspace."""
        files: list[Path] = []
        for path in self._workspace.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in extensions:
                continue
            if self._is_excluded(path):
                continue
            if path.stat().st_size > self._max_file_size:
                continue
            files.append(path)
        return sorted(files)

    def _is_excluded(self, path: Path) -> bool:
        """Check if a path is in an excluded directory."""
        parts = path.relative_to(self._workspace).parts
        return any(part in _EXCLUDED_DIRS for part in parts)

    def _load_file(self, file_path: Path) -> KnowledgeDocument | None:
        """Load a single file as a KnowledgeDocument with role classification."""
        try:
            content = file_path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, PermissionError, OSError) as exc:
            _log.warning(
                "git_repo_source.read_error",
                extra={"path": str(file_path), "error": str(exc)},
            )
            return None

        if not content.strip():
            return None

        relative_path = file_path.relative_to(self._workspace)
        knowledge_type = self._classify_file(relative_path)
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        tags = self._derive_tags(relative_path, knowledge_type)

        metadata = KnowledgeMetadata(
            knowledge_type=knowledge_type,
            repository=self._repository,
            project=self._project,
            file_path=str(relative_path),
            branch=self._branch,
            source="git_repo",
            last_indexed_at=datetime.now(UTC),
            language=self._infer_language(file_path),
            framework=self._framework,
            product=self._product,
            approval_status=self._approval_status,
            tags=tags,
        )

        return KnowledgeDocument(
            title=self._derive_title(relative_path, knowledge_type),
            content=content,
            metadata=metadata,
            source_uri=f"repo://{self._repository}/{relative_path}",
            content_hash=content_hash,
        )

    def _classify_file(self, relative_path: Path) -> KnowledgeType:
        """Classify a file by its role in the automation framework.

        Classification priority:
          1. Test files (test_, _test, .spec., .test.) → TEST_CASE
          2. Framework infrastructure (conftest, fixtures, base_*, utils) → AUTOMATION_CODE
          3. Config files (.yaml, .json, .toml) → AUTOMATION_CODE
          4. Documentation (.md, .rst) → PRODUCT_DOCUMENTATION
          5. Other code → AUTOMATION_CODE
        """
        filename_lower = relative_path.name.lower()
        path_str_lower = str(relative_path).lower()

        # Test files
        if any(pattern in filename_lower for pattern in _TEST_FILE_PATTERNS):
            return KnowledgeType.TEST_CASE

        # Test directories
        if any(part in {"tests", "test", "specs", "e2e", "integration"} for part in relative_path.parts):
            if relative_path.suffix.lower() in _CODE_EXTENSIONS:
                return KnowledgeType.TEST_CASE

        # Framework infrastructure
        if any(pattern in path_str_lower for pattern in _FRAMEWORK_FILE_PATTERNS):
            return KnowledgeType.AUTOMATION_CODE

        # Configuration
        if relative_path.suffix.lower() in _CONFIG_EXTENSIONS:
            return KnowledgeType.AUTOMATION_CODE

        # Documentation
        if relative_path.suffix.lower() in _DOC_EXTENSIONS:
            return KnowledgeType.PRODUCT_DOCUMENTATION

        # Default: automation code
        return KnowledgeType.AUTOMATION_CODE

    def _derive_tags(self, relative_path: Path, knowledge_type: KnowledgeType) -> list[str]:
        """Derive tags from file path and classification."""
        tags: list[str] = []

        # Add directory-based tags
        parts = relative_path.parts[:-1]  # Exclude filename
        for part in parts:
            normalized = part.lower().replace("_", "-")
            if normalized not in {"src", "lib", "app"}:
                tags.append(normalized)

        # Add role-based tags
        filename_lower = relative_path.name.lower()
        if "page" in filename_lower and ("object" in filename_lower or "component" in filename_lower):
            tags.append("page-object")
        if "fixture" in filename_lower or "conftest" in filename_lower:
            tags.append("fixture")
        if "client" in filename_lower or "api_client" in filename_lower:
            tags.append("api-client")
        if "helper" in filename_lower or "util" in filename_lower:
            tags.append("utility")

        # Add type-based tag
        tags.append(knowledge_type.value)

        return sorted(set(tags))

    def _derive_title(self, relative_path: Path, knowledge_type: KnowledgeType) -> str:
        """Derive a descriptive title from path and type."""
        stem = relative_path.stem
        type_label = knowledge_type.value.replace("_", " ").title()
        return f"[{type_label}] {stem}"

    def _infer_language(self, file_path: Path) -> str | None:
        """Infer programming language from file extension."""
        ext_map: dict[str, str] = {
            ".py": "python",
            ".ts": "typescript",
            ".tsx": "typescript",
            ".js": "javascript",
            ".jsx": "javascript",
            ".java": "java",
            ".cs": "csharp",
            ".rb": "ruby",
            ".go": "go",
            ".md": "en",
            ".rst": "en",
            ".yaml": "yaml",
            ".yml": "yaml",
            ".json": "json",
            ".toml": "toml",
        }
        return ext_map.get(file_path.suffix.lower())
