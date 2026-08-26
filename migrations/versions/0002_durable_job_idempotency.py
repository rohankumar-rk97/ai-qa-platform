"""Prevent duplicate active workflow operations."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_durable_job_idempotency"
down_revision: str | None = "0001_backend_persistence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Revision 0001 already creates this index, so guard the creation for
    # databases that were initialised before it was folded into that revision.
    op.create_index(
        "uq_jobs_active_workflow_operation",
        "jobs",
        ["workflow_id", "job_type"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('queued', 'running') AND workflow_id IS NOT NULL"
        ),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_jobs_active_workflow_operation", table_name="jobs", if_exists=True
    )
