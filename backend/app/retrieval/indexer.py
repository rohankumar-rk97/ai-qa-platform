import hashlib

from backend.app.retrieval.contracts import (
    Embedder,
    RepositoryDocument,
    RepositorySource,
    VectorStore,
)


class RepositoryIndexer:
    def __init__(
        self,
        source: RepositorySource,
        embedder: Embedder,
        store: VectorStore,
        *,
        chunk_size: int = 4000,
        overlap: int = 400,
    ) -> None:
        if chunk_size < 100 or overlap < 0 or overlap >= chunk_size:
            raise ValueError("Invalid chunk configuration")
        self.source = source
        self.embedder = embedder
        self.store = store
        self.chunk_size = chunk_size
        self.overlap = overlap

    async def index(self, repository: str, revision: str = "HEAD") -> int:
        documents = await self.source.documents(repository, revision)
        chunks = [chunk for document in documents for chunk in self._chunks(document)]
        if not chunks:
            await self.store.replace(repository, [], [])
            return 0
        vectors = await self.embedder.embed_documents([chunk.content for chunk in chunks])
        if len(vectors) != len(chunks):
            raise ValueError("Embedding provider returned an unexpected number of vectors")
        await self.store.replace(repository, chunks, vectors)
        return len(chunks)

    def _chunks(self, document: RepositoryDocument) -> list[RepositoryDocument]:
        if not document.content:
            return []
        result: list[RepositoryDocument] = []
        step = self.chunk_size - self.overlap
        for offset in range(0, len(document.content), step):
            content = document.content[offset : offset + self.chunk_size]
            digest = hashlib.sha256(content.encode()).hexdigest()
            result.append(
                RepositoryDocument(
                    path=document.path,
                    content=content,
                    metadata={
                        **document.metadata,
                        "offset": offset,
                        "content_hash": digest,
                    },
                )
            )
            if offset + self.chunk_size >= len(document.content):
                break
        return result
