import hashlib

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.database.models import KnowledgeChunkRecord
from backend.app.retrieval.contracts import RepositoryDocument, SearchResult


class PgVectorStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def replace(
        self, repository: str, documents: list[RepositoryDocument], vectors: list[list[float]]
    ) -> None:
        if len(documents) != len(vectors):
            raise ValueError("Every document must have an embedding")
        async with self.sessions.begin() as session:
            await session.execute(
                delete(KnowledgeChunkRecord).where(
                    KnowledgeChunkRecord.repository == repository
                )
            )
            session.add_all(
                [
                    KnowledgeChunkRecord(
                        repository=repository,
                        path=document.path,
                        content=document.content,
                        content_hash=str(
                            document.metadata.get(
                                "content_hash",
                                hashlib.sha256(document.content.encode()).hexdigest(),
                            )
                        ),
                        metadata_=document.metadata,
                        embedding=vector,
                    )
                    for document, vector in zip(documents, vectors, strict=True)
                ]
            )

    async def search(
        self, repository: str, vector: list[float], limit: int = 10
    ) -> list[SearchResult]:
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        distance = KnowledgeChunkRecord.embedding.cosine_distance(vector)
        async with self.sessions() as session:
            rows = (
                await session.execute(
                    select(KnowledgeChunkRecord, distance.label("distance"))
                    .where(KnowledgeChunkRecord.repository == repository)
                    .order_by(distance)
                    .limit(limit)
                )
            ).all()
        return [
            SearchResult(
                path=record.path,
                content=record.content,
                score=max(0.0, min(1.0, 1.0 - float(item_distance))),
                metadata=record.metadata_,
            )
            for record, item_distance in rows
        ]
