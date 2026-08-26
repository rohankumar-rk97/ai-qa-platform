from backend.app.retrieval.contracts import RepositoryDocument, SearchResult
from backend.app.retrieval.indexer import RepositoryIndexer


class Source:
    async def documents(self, repository: str, revision: str) -> list[RepositoryDocument]:
        return [RepositoryDocument(path="src/example.py", content="a" * 250)]


class Embedder:
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(text))] for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return [float(len(text))]


class Store:
    def __init__(self) -> None:
        self.documents: list[RepositoryDocument] = []
        self.vectors: list[list[float]] = []

    async def replace(
        self, repository: str, documents: list[RepositoryDocument], vectors: list[list[float]]
    ) -> None:
        self.documents = documents
        self.vectors = vectors

    async def search(
        self, repository: str, vector: list[float], limit: int = 10
    ) -> list[SearchResult]:
        return []


async def test_indexer_chunks_and_embeds_documents() -> None:
    store = Store()
    indexer = RepositoryIndexer(Source(), Embedder(), store, chunk_size=100, overlap=10)

    count = await indexer.index("repo")

    assert count == 3
    assert len(store.documents) == len(store.vectors) == 3
    assert all("content_hash" in document.metadata for document in store.documents)
