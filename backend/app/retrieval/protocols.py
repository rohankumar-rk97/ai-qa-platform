"""Protocols (interfaces) for the knowledge retrieval layer.

All retrieval components are defined as typing.Protocol classes so that
implementations can be swapped without changing consuming code. This supports:

  - Unit testing with in-memory fakes
  - Gradual migration (NullEmbedder → real embedder)
  - Multiple embedding backends (Azure OpenAI, local, etc.)
  - Multiple storage backends (pgvector, in-memory, external vector DB)
  - Pluggable knowledge sources (filesystem, git repos, ADO wikis, etc.)

The protocols here extend the original contracts.py with knowledge-type awareness,
document-level tracking, and the multi-source architecture required for the
two-phase (bootstrap → repository-aware) design.
"""

from __future__ import annotations

from typing import Protocol

from backend.app.retrieval.models import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeType,
    RetrievalQuery,
    RetrievalResult,
)


class EmbeddingProvider(Protocol):
    """Generates vector embeddings for text content.

    Implementations may target Azure OpenAI, local sentence-transformers,
    or any other embedding backend. The provider handles batching internally.
    """

    @property
    def dimension(self) -> int:
        """The dimensionality of produced embedding vectors."""
        ...

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of text strings into vectors.

        Args:
            texts: Non-empty list of text strings to embed.

        Returns:
            List of embedding vectors, one per input text. Each vector has
            length equal to ``self.dimension``.

        Raises:
            ValueError: If texts is empty.
            RuntimeError: If the embedding backend is unavailable.
        """
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string.

        Query embedding may use a different model variant or prefix than
        document embedding (e.g., "query: " prefix for asymmetric models).

        Args:
            text: The search query text.

        Returns:
            A single embedding vector of length ``self.dimension``.
        """
        ...


class ChunkingStrategy(Protocol):
    """Splits a KnowledgeDocument into chunks suitable for embedding.

    Different knowledge types require different chunking approaches:
      - Markdown docs: split on headings
      - OpenAPI specs: split per endpoint
      - Code files: split per function/class
      - Short documents: may produce a single chunk
    """

    def chunk(self, document: KnowledgeDocument) -> list[KnowledgeChunk]:
        """Split a document into chunks.

        Implementations must:
          - Preserve metadata from the parent document on each chunk
          - Set chunk_index sequentially starting from 0
          - Compute content_hash (SHA-256) for each chunk
          - Set start_offset and end_offset relative to document.content

        Args:
            document: The source document to chunk.

        Returns:
            Ordered list of chunks. May be empty only if document.content
            is effectively empty after preprocessing.
        """
        ...

    @property
    def supported_types(self) -> frozenset[KnowledgeType]:
        """Knowledge types this strategy can handle."""
        ...


class KnowledgeSource(Protocol):
    """Loads documents from an external knowledge source.

    Sources are pluggable: filesystem directories, git repositories,
    ADO wikis, OpenAPI spec URLs, etc. Each source produces
    KnowledgeDocument instances ready for chunking and indexing.
    """

    @property
    def source_id(self) -> str:
        """Unique identifier for this source (e.g., 'filesystem', 'git_repo', 'ado_wiki')."""
        ...

    async def load(self) -> list[KnowledgeDocument]:
        """Load all documents from this source.

        Returns:
            List of documents with populated metadata. May be empty if
            the source has no content (e.g., empty repository).

        Raises:
            RuntimeError: If the source is unreachable or misconfigured.
        """
        ...

    async def load_incremental(self, since_hash: str | None = None) -> list[KnowledgeDocument]:
        """Load only documents that changed since the given checkpoint.

        For sources that support incremental updates (git commits, file mtimes),
        this avoids re-indexing unchanged content.

        Args:
            since_hash: Opaque checkpoint string from the last successful index.
                        None means full load (equivalent to ``load()``).

        Returns:
            List of new or modified documents since the checkpoint.
        """
        ...


class KnowledgeStore(Protocol):
    """Persists and retrieves knowledge chunks with their embeddings.

    Extends the original VectorStore concept with knowledge-type filtering,
    document-level operations, and metadata-aware search.
    """

    async def upsert_chunks(self, chunks: list[KnowledgeChunk]) -> int:
        """Insert or update chunks (deduplicated by content_hash + source_uri).

        Args:
            chunks: Chunks with populated embeddings.

        Returns:
            Number of chunks actually written (new or updated).

        Raises:
            ValueError: If any chunk is missing its embedding.
        """
        ...

    async def delete_by_document(self, document_id: str) -> int:
        """Remove all chunks belonging to a specific document.

        Args:
            document_id: The UUID string of the parent document.

        Returns:
            Number of chunks deleted.
        """
        ...

    async def delete_by_source(self, source_uri: str) -> int:
        """Remove all chunks originating from a specific source URI.

        Useful when a file is deleted or a source is deregistered.

        Args:
            source_uri: The canonical source URI to purge.

        Returns:
            Number of chunks deleted.
        """
        ...

    async def search(self, query: RetrievalQuery, query_vector: list[float]) -> list[RetrievalResult]:
        """Perform vector similarity search with metadata filtering.

        Args:
            query: Structured query with filters and limits.
            query_vector: The embedded query vector.

        Returns:
            Ranked list of results sorted by relevance score (descending).
        """
        ...

    async def count(self, knowledge_type: KnowledgeType | None = None) -> int:
        """Count indexed chunks, optionally filtered by type.

        Args:
            knowledge_type: If provided, count only chunks of this type.

        Returns:
            Total number of matching chunks in the store.
        """
        ...


class KnowledgeIndexer(Protocol):
    """Orchestrates the full indexing pipeline: source → chunk → embed → store.

    This is the high-level interface that services call to index knowledge.
    It coordinates the source, chunking strategy, embedding provider, and store.
    """

    async def index_source(self, source: KnowledgeSource) -> int:
        """Index all documents from a knowledge source.

        Pipeline: load documents → select chunking strategy → chunk → embed → store.

        Args:
            source: The knowledge source to index.

        Returns:
            Total number of chunks indexed.
        """
        ...

    async def index_documents(self, documents: list[KnowledgeDocument]) -> int:
        """Index a pre-loaded list of documents.

        Useful when documents are already available (e.g., from a bootstrap
        configuration) and don't need to be loaded from an external source.

        Args:
            documents: Documents to chunk, embed, and store.

        Returns:
            Total number of chunks indexed.
        """
        ...

    async def remove_source(self, source_uri: str) -> int:
        """Remove all indexed content from a specific source.

        Args:
            source_uri: The source URI to purge.

        Returns:
            Number of chunks removed.
        """
        ...


class KnowledgeSearch(Protocol):
    """High-level search interface used by agents and services.

    Combines embedding, vector search, and optional reranking into a single
    call that returns prioritized results ready for agent consumption.
    """

    async def search(self, query: RetrievalQuery) -> list[RetrievalResult]:
        """Execute a knowledge search.

        Pipeline: embed query → vector search → apply priority reranking → filter.

        Args:
            query: Structured search request with filters.

        Returns:
            Ranked results respecting knowledge priority ordering and
            approval status preferences.
        """
        ...

    async def search_for_agent(self, query: RetrievalQuery) -> list["KnowledgeItem"]:
        """Search and return results in the KnowledgeItem format used by agents.

        Convenience method that calls ``search()`` and converts each result
        via ``RetrievalResult.to_knowledge_item()``.

        Args:
            query: Structured search request.

        Returns:
            List of KnowledgeItem instances ready for agent consumption.
        """
        ...


# Re-export for type annotations in consuming modules.
from backend.app.models.common import KnowledgeItem as KnowledgeItem  # noqa: E402
