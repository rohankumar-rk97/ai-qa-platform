from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Protocol


@dataclass(frozen=True)
class RepositoryDocument:
    path: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        path = PurePosixPath(self.path)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Document path must be repository-relative")


@dataclass(frozen=True)
class SearchResult:
    path: str
    content: str
    score: float
    metadata: dict[str, Any]


class RepositorySource(Protocol):
    async def documents(self, repository: str, revision: str) -> list[RepositoryDocument]: ...


class Embedder(Protocol):
    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


class VectorStore(Protocol):
    async def replace(
        self, repository: str, documents: list[RepositoryDocument], vectors: list[list[float]]
    ) -> None: ...

    async def search(
        self, repository: str, vector: list[float], limit: int = 10
    ) -> list[SearchResult]: ...
