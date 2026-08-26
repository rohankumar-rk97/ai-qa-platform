"""Filesystem knowledge source — loads documents from a local directory tree.

This is the primary source for Phase 1 (bootstrap knowledge):
  - Organization standards from config/knowledge/standards/
  - Framework guidelines from config/knowledge/framework/
  - QA guidelines from config/knowledge/qa/
  - Product documentation from config/knowledge/docs/
  - API specifications from config/knowledge/api-specs/

The directory structure maps to knowledge types via configurable mappings.
Files are loaded as KnowledgeDocument instances with metadata derived from
their path and a mapping configuration.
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

# File extensions that are considered indexable content.
_TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".txt", ".rst",
    ".yaml", ".yml", ".json",
    ".py", ".ts", ".js", ".tsx", ".jsx",
    ".java", ".cs", ".rb", ".go",
    ".spec", ".feature",
    ".toml", ".ini", ".cfg",
    ".html", ".xml",
})

# Default mapping from subdirectory names to knowledge types.
_DEFAULT_DIR_TYPE_MAP: dict[str, KnowledgeType] = {
    "standards": KnowledgeType.ORGANIZATION_STANDARD,
    "organization": KnowledgeType.ORGANIZATION_STANDARD,
    "framework": KnowledgeType.FRAMEWORK_GUIDELINE,
    "qa": KnowledgeType.QA_GUIDELINE,
    "qa-guidelines": KnowledgeType.QA_GUIDELINE,
    "docs": KnowledgeType.PRODUCT_DOCUMENTATION,
    "documentation": KnowledgeType.PRODUCT_DOCUMENTATION,
    "api-specs": KnowledgeType.API_SPECIFICATION,
    "api": KnowledgeType.API_SPECIFICATION,
    "openapi": KnowledgeType.API_SPECIFICATION,
    "architecture": KnowledgeType.ARCHITECTURE_DOCUMENT,
    "test-data": KnowledgeType.TEST_DATA,
    "tests": KnowledgeType.TEST_CASE,
    "automation": KnowledgeType.AUTOMATION_CODE,
}


class FilesystemSource:
    """Loads knowledge documents from a local directory tree.

    Scans the directory recursively for text files and produces
    KnowledgeDocument instances with metadata inferred from file paths
    and the directory-to-knowledge-type mapping.

    Args:
        root: Root directory to scan.
        knowledge_type: Override knowledge type for all files (ignores dir mapping).
        dir_type_map: Custom mapping from subdirectory names to knowledge types.
        project: Project name to tag on all documents.
        repository: Repository name to tag on all documents.
        framework: Framework to tag on all documents.
        product: Product/module to tag on all documents.
        approval_status: Default approval status for loaded documents.
        extensions: Allowed file extensions. None = use defaults.
        exclude_patterns: Glob patterns to exclude (e.g., "__pycache__", ".git").
        max_file_size: Maximum file size in bytes to index (skip larger files).
    """

    def __init__(
        self,
        root: Path,
        *,
        knowledge_type: KnowledgeType | None = None,
        dir_type_map: dict[str, KnowledgeType] | None = None,
        project: str | None = None,
        repository: str | None = None,
        framework: str | None = None,
        product: str | None = None,
        approval_status: ApprovalStatus = ApprovalStatus.APPROVED,
        extensions: frozenset[str] | None = None,
        exclude_patterns: list[str] | None = None,
        max_file_size: int = 512_000,
    ) -> None:
        if not root.is_dir():
            raise ValueError(f"Root directory does not exist: {root}")
        self._root = root.resolve()
        self._knowledge_type_override = knowledge_type
        self._dir_type_map = dir_type_map or _DEFAULT_DIR_TYPE_MAP
        self._project = project
        self._repository = repository
        self._framework = framework
        self._product = product
        self._approval_status = approval_status
        self._extensions = extensions or _TEXT_EXTENSIONS
        self._exclude_patterns = exclude_patterns or [
            "__pycache__", ".git", ".venv", "node_modules", ".mypy_cache",
            ".pytest_cache", ".ruff_cache", "dist", "build",
        ]
        self._max_file_size = max_file_size

    @property
    def source_id(self) -> str:
        """Unique identifier for this source."""
        return f"filesystem:{self._root}"

    async def load(self) -> list[KnowledgeDocument]:
        """Load all documents from the directory tree.

        Returns:
            List of KnowledgeDocument instances with populated metadata.
        """
        documents: list[KnowledgeDocument] = []

        for file_path in self._iter_files():
            doc = self._load_file(file_path)
            if doc is not None:
                documents.append(doc)

        _log.info(
            "filesystem_source.loaded",
            extra={
                "root": str(self._root),
                "document_count": len(documents),
            },
        )
        return documents

    async def load_incremental(self, since_hash: str | None = None) -> list[KnowledgeDocument]:
        """Load documents incrementally based on content hashes.

        For filesystem sources, incremental loading re-reads all files but
        the indexer's deduplication (via content_hash) ensures only changed
        content is re-embedded and stored.

        If since_hash is None, performs a full load.

        Args:
            since_hash: Not used for filesystem sources (always full scan).

        Returns:
            All documents (deduplication happens at the indexer level).
        """
        # Filesystem sources don't track checkpoints — always return all docs.
        # The indexer handles deduplication via content_hash.
        return await self.load()

    def _iter_files(self) -> list[Path]:
        """Recursively iterate indexable files in the root directory."""
        files: list[Path] = []
        for path in self._root.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in self._extensions:
                continue
            if self._is_excluded(path):
                continue
            if path.stat().st_size > self._max_file_size:
                _log.debug(
                    "filesystem_source.skipping_large_file",
                    extra={"path": str(path), "size": path.stat().st_size},
                )
                continue
            files.append(path)
        return sorted(files)

    def _is_excluded(self, path: Path) -> bool:
        """Check if a path matches any exclusion pattern."""
        parts = path.relative_to(self._root).parts
        return any(
            exclude in parts for exclude in self._exclude_patterns
        )

    def _load_file(self, file_path: Path) -> KnowledgeDocument | None:
        """Load a single file as a KnowledgeDocument."""
        try:
            content = file_path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, PermissionError, OSError) as exc:
            _log.warning(
                "filesystem_source.read_error",
                extra={"path": str(file_path), "error": str(exc)},
            )
            return None

        if not content.strip():
            return None

        relative_path = file_path.relative_to(self._root)
        knowledge_type = self._resolve_knowledge_type(relative_path)
        content_hash = hashlib.sha256(content.encode()).hexdigest()

        metadata = KnowledgeMetadata(
            knowledge_type=knowledge_type,
            repository=self._repository,
            project=self._project,
            file_path=str(relative_path),
            source="filesystem",
            last_indexed_at=datetime.now(UTC),
            language=self._infer_language(file_path),
            framework=self._framework,
            product=self._product,
            approval_status=self._approval_status,
        )

        return KnowledgeDocument(
            title=self._derive_title(relative_path),
            content=content,
            metadata=metadata,
            source_uri=f"file://{relative_path}",
            content_hash=content_hash,
        )

    def _resolve_knowledge_type(self, relative_path: Path) -> KnowledgeType:
        """Determine knowledge type from directory structure."""
        if self._knowledge_type_override:
            return self._knowledge_type_override

        # Check each path component against the directory mapping
        for part in relative_path.parts:
            normalized = part.lower().replace("_", "-")
            if normalized in self._dir_type_map:
                return self._dir_type_map[normalized]

        # Default based on file extension
        ext = relative_path.suffix.lower()
        if ext in {".yaml", ".yml", ".json"} and "spec" in str(relative_path).lower():
            return KnowledgeType.API_SPECIFICATION
        if ext in {".md", ".markdown", ".rst", ".txt"}:
            return KnowledgeType.PRODUCT_DOCUMENTATION
        if ext in {".py", ".ts", ".js", ".java", ".cs"}:
            return KnowledgeType.AUTOMATION_CODE

        return KnowledgeType.PRODUCT_DOCUMENTATION

    def _derive_title(self, relative_path: Path) -> str:
        """Derive a human-readable title from the file path."""
        stem = relative_path.stem
        # Convert kebab-case and snake_case to title case
        title = stem.replace("-", " ").replace("_", " ").title()
        return f"{title} ({relative_path.suffix.lstrip('.')})"

    def _infer_language(self, file_path: Path) -> str | None:
        """Infer language from file extension."""
        ext_to_lang: dict[str, str] = {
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
            ".txt": "en",
            ".yaml": "yaml",
            ".yml": "yaml",
            ".json": "json",
        }
        return ext_to_lang.get(file_path.suffix.lower())
