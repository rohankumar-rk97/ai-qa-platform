"""Add knowledge documents table and type-aware columns to knowledge_chunks.

Extends the knowledge layer to support:
  - Document-level tracking (knowledge_documents table)
  - Knowledge type classification per chunk
  - Approval status for retrieval priority
  - Source URI for provenance tracking
  - Chunk ordering within documents

The existing knowledge_chunks table gains new nullable columns for backward
compatibility with data indexed before this migration. New inserts should
populate all new columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_knowledge_docs"
down_revision: str | None = "0002_durable_job_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- knowledge_documents: document-level tracking ---
    op.create_table(
        "knowledge_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(1024), nullable=False),
        sa.Column("source_uri", sa.String(2048), nullable=False),
        sa.Column("knowledge_type", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("repository", sa.String(512)),
        sa.Column("project", sa.String(256)),
        sa.Column("branch", sa.String(256)),
        sa.Column("file_path", sa.String(1024)),
        sa.Column("framework", sa.String(128)),
        sa.Column("product", sa.String(256)),
        sa.Column("language", sa.String(64)),
        sa.Column(
            "approval_status",
            sa.String(32),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("metadata", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("chunk_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "knowledge_type IN ("
            "'organization_standard','framework_guideline','architecture_document',"
            "'qa_guideline','automation_code','test_case','test_data',"
            "'product_documentation','api_specification')",
            name="ck_knowledge_documents_type",
        ),
        sa.CheckConstraint(
            "approval_status IN ('pending','approved','rejected','draft')",
            name="ck_knowledge_documents_approval",
        ),
    )
    op.create_index(
        "ix_knowledge_documents_source_uri",
        "knowledge_documents",
        ["source_uri"],
    )
    op.create_index(
        "ix_knowledge_documents_knowledge_type",
        "knowledge_documents",
        ["knowledge_type"],
    )
    op.create_index(
        "ix_knowledge_documents_repository",
        "knowledge_documents",
        ["repository"],
    )
    op.create_index(
        "ix_knowledge_documents_approval_status",
        "knowledge_documents",
        ["approval_status"],
    )
    op.create_index(
        "uq_knowledge_documents_source_hash",
        "knowledge_documents",
        ["source_uri", "content_hash"],
        unique=True,
    )

    # --- Extend knowledge_chunks with type-aware columns ---
    # All new columns are nullable for backward compatibility with existing data.
    op.add_column(
        "knowledge_chunks",
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("knowledge_documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("knowledge_type", sa.String(64), nullable=True),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("source_uri", sa.String(2048), nullable=True),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("chunk_index", sa.Integer, nullable=True),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column(
            "approval_status",
            sa.String(32),
            nullable=True,
        ),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("framework", sa.String(128), nullable=True),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("product", sa.String(256), nullable=True),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("project", sa.String(256), nullable=True),
    )

    # Indexes for the new columns on knowledge_chunks
    op.create_index(
        "ix_knowledge_chunks_document_id",
        "knowledge_chunks",
        ["document_id"],
    )
    op.create_index(
        "ix_knowledge_chunks_knowledge_type",
        "knowledge_chunks",
        ["knowledge_type"],
    )
    op.create_index(
        "ix_knowledge_chunks_source_uri",
        "knowledge_chunks",
        ["source_uri"],
    )
    op.create_index(
        "ix_knowledge_chunks_approval_status",
        "knowledge_chunks",
        ["approval_status"],
    )
    # Composite index for filtered vector search (type + approval + repository)
    op.create_index(
        "ix_knowledge_chunks_type_approval_repo",
        "knowledge_chunks",
        ["knowledge_type", "approval_status", "repository"],
    )


def downgrade() -> None:
    # Drop indexes on knowledge_chunks new columns
    op.drop_index("ix_knowledge_chunks_type_approval_repo", table_name="knowledge_chunks")
    op.drop_index("ix_knowledge_chunks_approval_status", table_name="knowledge_chunks")
    op.drop_index("ix_knowledge_chunks_source_uri", table_name="knowledge_chunks")
    op.drop_index("ix_knowledge_chunks_knowledge_type", table_name="knowledge_chunks")
    op.drop_index("ix_knowledge_chunks_document_id", table_name="knowledge_chunks")

    # Drop new columns from knowledge_chunks
    op.drop_column("knowledge_chunks", "project")
    op.drop_column("knowledge_chunks", "product")
    op.drop_column("knowledge_chunks", "framework")
    op.drop_column("knowledge_chunks", "approval_status")
    op.drop_column("knowledge_chunks", "chunk_index")
    op.drop_column("knowledge_chunks", "source_uri")
    op.drop_column("knowledge_chunks", "knowledge_type")
    op.drop_column("knowledge_chunks", "document_id")

    # Drop knowledge_documents table
    op.drop_table("knowledge_documents")
