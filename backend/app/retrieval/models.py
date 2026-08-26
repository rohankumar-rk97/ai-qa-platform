"""Domain models for the knowledge retrieval layer.

Defines the vocabulary shared across all retrieval components:
  - KnowledgeType enum — classifies what kind of knowledge a document represents
  - ApprovalStatus — tracks whether indexed content has been human-approved
  - KnowledgeMetadata — structured metadata attached to every chunk
  - KnowledgeDocument — a single document before chunking
  - KnowledgeChunk — a chunk ready for embedding and storage
  - RetrievalResult — a ranked search result returned to agents
  - RetrievalQuery — a structured search request with filters

Phase 1 (bootstrap): The system works with PRODUCT_DOCUMENTATION, API_SPECIFICATION,
QA_GUIDELINE, FRAMEWORK_GUIDELINE, ORGANIZATION_STANDARD, and ARCHITECTURE_DOCUMENT
before any automation code exists.

Phase 2 (repository-aware): Once approved code is committed, AUTOMATION_CODE,
TEST_CASE, and TEST_DATA knowledge types become progressively more important.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import ConfigDict, Field, field_validator

from backend.app.models.common import StrictModel


class KnowledgeType(StrEnum):
    """Classification of knowledge documents.

    Ordered roughly by priority during generation (higher = preferred source).
    """

    ORGANIZATION_STANDARD = "organization_standard"
    FRAMEWORK_GUIDELINE = "framework_guideline"
    ARCHITECTURE_DOCUMENT = "architecture_document"
    QA_GUIDELINE = "qa_guideline"
    AUTOMATION_CODE = "automation_code"
    TEST_CASE = "test_case"
    TEST_DATA = "test_data"
    PRODUCT_DOCUMENTATION = "product_documentation"
    API_SPECIFICATION = "api_specification"


# Priority ordering for knowledge-type-based reranking.
# Lower index = higher priority when the agent resolves conflicting information.
KNOWLEDGE_PRIORITY: list[KnowledgeType] = [
    KnowledgeType.ORGANIZATION_STANDARD,
    KnowledgeType.FRAMEWORK_GUIDELINE,
    KnowledgeType.AUTOMATION_CODE,
    KnowledgeType.ARCHITECTURE_DOCUMENT,
    KnowledgeType.QA_GUIDELINE,
    KnowledgeType.TEST_CASE,
    KnowledgeType.PRODUCT_DOCUMENTATION,
    KnowledgeType.API_SPECIFICATION,
    KnowledgeType.TEST_DATA,
]


class ApprovalStatus(StrEnum):
    """Whether indexed content has been human-reviewed and approved.

    Approved content takes precedence over pending/draft content during retrieval.
    """

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    DRAFT = "draft"


class KnowledgeMetadata(StrictModel):
    """Structured metadata attached to every indexed knowledge chunk.

    Designed to support rich filtering during retrieval without requiring
    full-text search across metadata fields.
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    knowledge_type: KnowledgeType
    repository: str | None = None
    project: str | None = None
    file_path: str | None = None
    branch: str | None = None
    version: str | None = None
    source: str | None = Field(
        default=None,
        description="Origin of the document: 'file', 'ado_wiki', 'openapi', 'git_repo', etc.",
    )
    last_indexed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    language: str | None = Field(
        default=None, description="Programming language or natural language code (e.g. 'python', 'en')"
    )
    framework: str | None = Field(
        default=None, description="Automation framework: 'playwright', 'pytest', 'rest_assured', etc."
    )
    product: str | None = Field(
        default=None, description="Product or module this knowledge relates to."
    )
    approval_status: ApprovalStatus = ApprovalStatus.PENDING
    tags: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(
        default_factory=dict,
        description="Unstructured extension metadata for source-specific fields.",
    )

    @field_validator("file_path", mode="before")
    @classmethod
    def validate_file_path(cls, value: object) -> object:
        """Reject absolute or traversal paths."""
        if not isinstance(value, str) or not value.strip():
            return value
        if value.startswith(("/", "~")) or ".." in value.split("/"):
            raise ValueError("file_path must be repository-relative (no absolute, ~, or ..)")
        return value


class KnowledgeDocument(StrictModel):
    """A single source document before chunking.

    Represents the full content of a file, API spec endpoint, wiki page, or
    other knowledge artifact as ingested from its source.
    """

    id: UUID = Field(default_factory=uuid4)
    title: str = Field(min_length=1, max_length=1024)
    content: str = Field(min_length=1)
    metadata: KnowledgeMetadata
    source_uri: str = Field(
        min_length=1,
        description="Canonical URI identifying this document's origin (file path, URL, etc.)",
    )
    content_hash: str | None = Field(
        default=None,
        description="SHA-256 hash of content for deduplication and change detection.",
    )
    indexed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("source_uri", mode="before")
    @classmethod
    def validate_source_uri(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("source_uri must not be blank")
        return value


class KnowledgeChunk(StrictModel):
    """A chunk of a KnowledgeDocument, ready for embedding and vector storage.

    Chunks inherit metadata from their parent document plus positional info.
    """

    id: UUID = Field(default_factory=uuid4)
    document_id: UUID
    content: str = Field(min_length=1)
    metadata: KnowledgeMetadata
    source_uri: str
    chunk_index: int = Field(ge=0, description="Zero-based position within the parent document.")
    start_offset: int = Field(ge=0, description="Character offset in the original content.")
    end_offset: int = Field(ge=0, description="End character offset (exclusive).")
    content_hash: str = Field(
        min_length=1,
        description="SHA-256 hash of this chunk's content for deduplication.",
    )
    embedding: list[float] | None = Field(
        default=None, description="Populated after embedding; None before."
    )


class RetrievalQuery(StrictModel):
    """Structured search request with optional filters.

    Supports both semantic (vector similarity) and metadata-filtered retrieval.
    """

    query: str = Field(min_length=1, description="Natural-language search query.")
    knowledge_types: list[KnowledgeType] | None = Field(
        default=None, description="Filter to specific knowledge types. None = all types."
    )
    repository: str | None = Field(
        default=None, description="Scope results to a specific repository."
    )
    project: str | None = Field(
        default=None, description="Scope results to a specific project."
    )
    framework: str | None = Field(
        default=None, description="Filter by automation framework."
    )
    product: str | None = Field(
        default=None, description="Filter by product/module."
    )
    approval_status: ApprovalStatus | None = Field(
        default=None, description="Filter by approval status. None = all statuses."
    )
    tags: list[str] | None = Field(
        default=None, description="Filter chunks that have ALL of these tags."
    )
    limit: int = Field(default=10, ge=1, le=100)
    min_score: float = Field(
        default=0.0, ge=0.0, le=1.0, description="Minimum similarity score threshold."
    )
    prioritize_approved: bool = Field(
        default=True,
        description="When True, approved content is ranked higher than pending/draft.",
    )


class RetrievalResult(StrictModel):
    """A single ranked search result returned to agents.

    Designed to be directly convertible to the existing KnowledgeItem model
    used by QA agents.
    """

    chunk_id: UUID
    document_id: UUID
    content: str
    score: float = Field(ge=0.0, le=1.0)
    metadata: KnowledgeMetadata
    source_uri: str
    chunk_index: int = Field(ge=0)

    def to_knowledge_item(self) -> "KnowledgeItem":
        """Convert to the KnowledgeItem format expected by existing agents.

        This bridges the new retrieval layer with the existing agent interface
        so agents can consume retrieval results without modification.
        """
        from backend.app.models.common import KnowledgeItem

        return KnowledgeItem(
            id=str(self.chunk_id),
            source_type=self.metadata.knowledge_type.value,
            source_uri=self.source_uri,
            content=self.content,
            score=self.score,
            metadata={
                "document_id": str(self.document_id),
                "chunk_index": self.chunk_index,
                "repository": self.metadata.repository,
                "project": self.metadata.project,
                "file_path": self.metadata.file_path,
                "framework": self.metadata.framework,
                "product": self.metadata.product,
                "approval_status": self.metadata.approval_status.value,
                "tags": self.metadata.tags,
            },
        )
