"""Knowledge retrieval layer for the AI QA platform.

Provides a pluggable, knowledge-type-aware retrieval system that supports
two operational phases:

  Phase 1 — Bootstrap Knowledge:
    Before any automation code exists, the system indexes organization standards,
    framework guidelines, QA guidelines, API specifications, and product
    documentation. This provides the foundation for generating the initial
    automation framework.

  Phase 2 — Repository-Aware Knowledge:
    Once approved automation code is committed, the system indexes existing
    test cases, page objects, utilities, fixtures, and patterns. Future
    automation generation retrieves and reuses these patterns rather than
    generating from scratch.

Architecture:
  KnowledgeSource → KnowledgeIndexingPipeline → (ChunkingRouter → EmbeddingProvider → KnowledgeStore)
                                                                    ↓
                                              KnowledgeSearchService → agents (via KnowledgeItem)

Backward Compatibility:
  The original contracts (Embedder, VectorStore, RepositorySource, RepositoryDocument,
  SearchResult) and implementations (PgVectorStore, RepositoryIndexer) remain available
  for existing code that uses the simpler repository-scoped interface.
"""

# --- Original contracts (backward compatibility) ---
from backend.app.retrieval.contracts import (
    Embedder,
    RepositoryDocument,
    RepositorySource,
    SearchResult,
    VectorStore,
)
from backend.app.retrieval.indexer import RepositoryIndexer
from backend.app.retrieval.pgvector_store import PgVectorStore

# --- New knowledge-type-aware layer ---
from backend.app.retrieval.models import (
    ApprovalStatus,
    KNOWLEDGE_PRIORITY,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeMetadata,
    KnowledgeType,
    RetrievalQuery,
    RetrievalResult,
)
from backend.app.retrieval.protocols import (
    ChunkingStrategy,
    EmbeddingProvider,
    KnowledgeIndexer,
    KnowledgeSearch,
    KnowledgeSource,
    KnowledgeStore,
)
from backend.app.retrieval.chunking import (
    ChunkingRouter,
    CodeChunker,
    FixedSizeChunker,
    MarkdownChunker,
    OpenAPIChunker,
)
from backend.app.retrieval.embedding import (
    LiteLLMEmbeddingProvider,
    NullEmbeddingProvider,
)
from backend.app.retrieval.knowledge_indexer import KnowledgeIndexingPipeline
from backend.app.retrieval.search import KnowledgeSearchService
from backend.app.retrieval.sources import FilesystemSource, GitRepositorySource

__all__ = [
    # Original contracts (backward compatibility)
    "Embedder",
    "PgVectorStore",
    "RepositoryDocument",
    "RepositoryIndexer",
    "RepositorySource",
    "SearchResult",
    "VectorStore",
    # Models and enums
    "ApprovalStatus",
    "KNOWLEDGE_PRIORITY",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "KnowledgeMetadata",
    "KnowledgeType",
    "RetrievalQuery",
    "RetrievalResult",
    # Protocols
    "ChunkingStrategy",
    "EmbeddingProvider",
    "KnowledgeIndexer",
    "KnowledgeSearch",
    "KnowledgeSource",
    "KnowledgeStore",
    # Chunking
    "ChunkingRouter",
    "CodeChunker",
    "FixedSizeChunker",
    "MarkdownChunker",
    "OpenAPIChunker",
    # Embedding
    "LiteLLMEmbeddingProvider",
    "NullEmbeddingProvider",
    # Indexing
    "KnowledgeIndexingPipeline",
    # Search
    "KnowledgeSearchService",
    # Sources
    "FilesystemSource",
    "GitRepositorySource",
]
