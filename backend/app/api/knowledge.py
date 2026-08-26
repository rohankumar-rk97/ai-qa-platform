"""Knowledge management API — reindex and status endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.security import Principal, current_principal, require_role
from backend.app.database.session import get_session

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])

Session = Annotated[AsyncSession, Depends(get_session)]
Authenticated = Annotated[Principal, Depends(current_principal)]
AdminOnly = Annotated[Principal, Depends(require_role("qa.admin"))]


class ReindexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: str = Field(min_length=1, max_length=512)
    workspace_path: str | None = Field(
        default=None,
        max_length=1024,
        description="Path to the cloned workspace directory. Auto-detected if omitted.",
    )
    branch: str = Field(default="main", min_length=1, max_length=256)
    full: bool = Field(
        default=False,
        description="Force a full reindex (default: incremental with deduplication).",
    )

    @field_validator("repository")
    @classmethod
    def validate_repository(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("repository must not be blank")
        if cleaned.startswith(("/", "~")) or ".." in cleaned.split("/"):
            raise ValueError("repository must be a configured repository name (no paths)")
        return cleaned

    @field_validator("workspace_path")
    @classmethod
    def validate_workspace_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        # Reject traversal attempts
        if ".." in cleaned.split("/"):
            raise ValueError("workspace_path must not contain path traversal")
        return cleaned


class ReindexResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: str
    chunks_indexed: int
    message: str


@router.post(
    "/reindex",
    response_model=ReindexResponse,
    status_code=status.HTTP_200_OK,
    summary="Reindex knowledge for a repository",
)
async def reindex_knowledge(
    request: ReindexRequest,
    principal: AdminOnly,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Session,
) -> ReindexResponse:
    """Trigger knowledge reindexing for a repository workspace.

    Requires the qa.admin role. Loads documents from the repository workspace,
    chunks, embeds, and stores them in the vector store — replacing stale content.
    """
    from backend.app.database.session import SessionFactory
    from backend.app.retrieval.embedding import LiteLLMEmbeddingProvider
    from backend.app.retrieval.knowledge_indexer import KnowledgeIndexingPipeline
    from backend.app.retrieval.pgvector_store import PgVectorStore
    from backend.app.retrieval.sources.git_repo import GitRepositorySource

    if not settings.embedding_model:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Embedding provider not configured (EMBEDDING_MODEL is unset).",
        )

    # Validate repository is allowlisted
    from backend.app.api.router import ensure_allowed_repository

    ensure_allowed_repository(request.repository, settings)

    # Resolve workspace path
    workspace: Path
    if request.workspace_path:
        workspace = Path(request.workspace_path)
    else:
        workspace_root = settings.repository_workspace_root
        if not workspace_root.is_dir():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workspace root does not exist: {workspace_root}",
            )
        candidates = sorted(
            (p for p in workspace_root.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No workspace directories found. Clone the repository first.",
            )
        workspace = candidates[0]

    if not workspace.is_dir():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace path does not exist: {workspace}",
        )

    # Build indexing pipeline
    api_key = (
        settings.embedding_api_key.get_secret_value()
        if settings.embedding_api_key
        else None
    )
    embedding_provider = LiteLLMEmbeddingProvider(
        model=settings.embedding_model,
        api_key=api_key,
        base_url=settings.embedding_base_url,
        api_version=settings.embedding_api_version,
        dimension=settings.embedding_dimension,
    )
    vector_store = PgVectorStore(SessionFactory)
    indexer = KnowledgeIndexingPipeline(
        embedder=embedding_provider,
        store=vector_store,  # type: ignore[arg-type]  # PgVectorStore satisfies KnowledgeStore at runtime
    )

    source = GitRepositorySource(
        workspace,
        repository=request.repository,
        branch=request.branch,
    )

    try:
        if request.full:
            count = await indexer.index_source(source)
        else:
            count = await indexer.index_source_incremental(source)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Indexing failed: {exc}",
        ) from exc

    mode = "full" if request.full else "incremental"
    return ReindexResponse(
        repository=request.repository,
        chunks_indexed=count,
        message=f"Successfully indexed {count} chunks ({mode} mode).",
    )
