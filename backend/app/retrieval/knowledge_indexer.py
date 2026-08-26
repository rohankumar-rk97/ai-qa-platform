"""Knowledge indexer — orchestrates the full indexing pipeline.

Pipeline: KnowledgeSource → load documents → ChunkingRouter → embed → KnowledgeStore.

This replaces the simpler RepositoryIndexer (in indexer.py) with a knowledge-type-aware
pipeline that supports:
  - Multiple knowledge sources (filesystem, git, wiki, etc.)
  - Type-specific chunking via ChunkingRouter
  - Batch embedding with configurable provider
  - Document-level deduplication via content_hash
  - Incremental indexing (only changed documents)
  - Observability via structured logging

The original RepositoryIndexer remains available for backward compatibility with
existing code that uses the simpler repository-scoped contract.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime

from backend.app.retrieval.chunking import ChunkingRouter
from backend.app.retrieval.models import (
    KnowledgeChunk,
    KnowledgeDocument,
)
from backend.app.retrieval.protocols import (
    EmbeddingProvider,
    KnowledgeSource,
    KnowledgeStore,
)

_log = logging.getLogger(__name__)


class KnowledgeIndexingPipeline:
    """Orchestrates the full knowledge indexing pipeline.

    Coordinates source loading, chunking, embedding, and storage into a single
    high-level interface. Designed to handle both Phase 1 (bootstrap knowledge
    from static files) and Phase 2 (repository-aware indexing of approved code).

    Args:
        embedder: Provider for generating text embeddings.
        store: Persistence layer for chunks and their vectors.
        chunker: Router that selects the appropriate chunking strategy per document.
        embedding_batch_size: Max chunks to embed in a single API call.
    """

    def __init__(
        self,
        *,
        embedder: EmbeddingProvider,
        store: KnowledgeStore,
        chunker: ChunkingRouter | None = None,
        embedding_batch_size: int = 50,
    ) -> None:
        if embedding_batch_size < 1:
            raise ValueError("embedding_batch_size must be >= 1")

        self._embedder = embedder
        self._store = store
        self._chunker = chunker or ChunkingRouter()
        self._embedding_batch_size = embedding_batch_size

    async def index_source(self, source: KnowledgeSource) -> int:
        """Index all documents from a knowledge source.

        Pipeline: load → deduplicate → chunk → embed → store.

        Args:
            source: The knowledge source to index.

        Returns:
            Total number of chunks indexed.

        Raises:
            RuntimeError: If embedding or storage fails.
        """
        _log.info(
            "knowledge_indexer.indexing_source",
            extra={"source_id": source.source_id},
        )

        documents = await source.load()
        if not documents:
            _log.info(
                "knowledge_indexer.source_empty",
                extra={"source_id": source.source_id},
            )
            return 0

        count = await self.index_documents(documents)

        _log.info(
            "knowledge_indexer.source_indexed",
            extra={
                "source_id": source.source_id,
                "document_count": len(documents),
                "chunk_count": count,
            },
        )
        return count

    async def index_source_incremental(
        self, source: KnowledgeSource, since_hash: str | None = None
    ) -> int:
        """Index only documents that changed since the last checkpoint.

        Args:
            source: The knowledge source to index incrementally.
            since_hash: Opaque checkpoint from the last successful index.

        Returns:
            Total number of new/updated chunks indexed.
        """
        _log.info(
            "knowledge_indexer.incremental_index",
            extra={
                "source_id": source.source_id,
                "since_hash": since_hash,
            },
        )

        documents = await source.load_incremental(since_hash)
        if not documents:
            _log.info(
                "knowledge_indexer.no_changes",
                extra={"source_id": source.source_id},
            )
            return 0

        return await self.index_documents(documents)

    async def index_documents(self, documents: list[KnowledgeDocument]) -> int:
        """Index a pre-loaded list of documents.

        Useful for Phase 1 bootstrap when documents are constructed from
        configuration files rather than loaded from an external source.

        Args:
            documents: Documents to chunk, embed, and store.

        Returns:
            Total number of chunks indexed.

        Raises:
            RuntimeError: If embedding fails.
            ValueError: If documents list is empty.
        """
        if not documents:
            return 0

        _log.info(
            "knowledge_indexer.indexing_documents",
            extra={"document_count": len(documents)},
        )

        # Ensure content hashes are set for deduplication
        documents = [self._ensure_content_hash(doc) for doc in documents]

        # Chunk all documents
        all_chunks: list[KnowledgeChunk] = []
        for doc in documents:
            chunks = self._chunker.chunk(doc)
            all_chunks.extend(chunks)

        if not all_chunks:
            _log.warning(
                "knowledge_indexer.no_chunks_produced",
                extra={"document_count": len(documents)},
            )
            return 0

        _log.info(
            "knowledge_indexer.chunking_complete",
            extra={
                "document_count": len(documents),
                "chunk_count": len(all_chunks),
            },
        )

        # Embed chunks in batches
        all_chunks = await self._embed_chunks(all_chunks)

        # Store chunks
        stored_count = await self._store.upsert_chunks(all_chunks)

        _log.info(
            "knowledge_indexer.indexing_complete",
            extra={
                "document_count": len(documents),
                "chunk_count": len(all_chunks),
                "stored_count": stored_count,
            },
        )

        return stored_count

    async def remove_source(self, source_uri: str) -> int:
        """Remove all indexed content from a specific source URI.

        Args:
            source_uri: The source URI to purge.

        Returns:
            Number of chunks removed.
        """
        _log.info(
            "knowledge_indexer.removing_source",
            extra={"source_uri": source_uri},
        )
        count = await self._store.delete_by_source(source_uri)
        _log.info(
            "knowledge_indexer.source_removed",
            extra={"source_uri": source_uri, "chunks_removed": count},
        )
        return count

    async def remove_document(self, document_id: str) -> int:
        """Remove all chunks belonging to a specific document.

        Args:
            document_id: The UUID string of the document to remove.

        Returns:
            Number of chunks removed.
        """
        count = await self._store.delete_by_document(document_id)
        _log.info(
            "knowledge_indexer.document_removed",
            extra={"document_id": document_id, "chunks_removed": count},
        )
        return count

    async def reindex_documents(self, documents: list[KnowledgeDocument]) -> int:
        """Remove existing chunks for these documents and re-index them.

        Useful when chunking strategy or embedding model changes and all
        content needs to be reprocessed.

        Args:
            documents: Documents to re-index.

        Returns:
            Total number of chunks stored after reindexing.
        """
        for doc in documents:
            await self._store.delete_by_document(str(doc.id))

        return await self.index_documents(documents)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _embed_chunks(self, chunks: list[KnowledgeChunk]) -> list[KnowledgeChunk]:
        """Embed all chunks in batches, mutating the embedding field.

        Args:
            chunks: Chunks with content but no embeddings yet.

        Returns:
            Same chunks with embedding field populated.

        Raises:
            RuntimeError: If embedding provider fails.
        """
        texts = [chunk.content for chunk in chunks]
        all_embeddings: list[list[float]] = []

        for batch_start in range(0, len(texts), self._embedding_batch_size):
            batch = texts[batch_start: batch_start + self._embedding_batch_size]
            batch_embeddings = await self._embedder.embed_texts(batch)
            all_embeddings.extend(batch_embeddings)

        if len(all_embeddings) != len(chunks):
            raise RuntimeError(
                f"Embedding count mismatch: expected {len(chunks)}, got {len(all_embeddings)}"
            )

        # Update chunks with embeddings
        embedded_chunks: list[KnowledgeChunk] = []
        for chunk, embedding in zip(chunks, all_embeddings, strict=True):
            embedded_chunks.append(chunk.model_copy(update={"embedding": embedding}))

        return embedded_chunks

    def _ensure_content_hash(self, document: KnowledgeDocument) -> KnowledgeDocument:
        """Ensure the document has a content_hash for deduplication."""
        if document.content_hash:
            return document
        content_hash = hashlib.sha256(document.content.encode()).hexdigest()
        return document.model_copy(
            update={
                "content_hash": content_hash,
                "indexed_at": datetime.now(UTC),
            }
        )
