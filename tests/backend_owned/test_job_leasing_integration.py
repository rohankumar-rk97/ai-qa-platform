import os
from datetime import UTC, datetime, timedelta

import pytest
from backend.app.database.models import Base, JobRecord
from backend.app.database.repositories import JobRepository
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration


@pytest.mark.skipif(
    "TEST_DATABASE_URL" not in os.environ,
    reason="TEST_DATABASE_URL is required for PostgreSQL lease integration tests",
)
async def test_job_claim_expiry_and_retry_are_owner_safe() -> None:
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"])
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.run_sync(Base.metadata.create_all)
    try:
        async with sessions() as session:
            job = JobRecord(job_type="lease-test", payload={}, max_attempts=2)
            session.add(job)
            await session.commit()
            job_id = job.id

        async with sessions() as session:
            claimed = await JobRepository(session).claim("worker-a", lease_seconds=5)
            assert claimed is not None
            assert claimed.id == job_id
            claimed.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()

        async with sessions() as session:
            reclaimed = await JobRepository(session).claim("worker-b", lease_seconds=5)
            assert reclaimed is not None
            assert reclaimed.id == job_id
            with pytest.raises(LookupError):
                await JobRepository(session).complete(job_id, "worker-a", {})
            await session.rollback()
            failed = await JobRepository(session).fail(job_id, "worker-b", "failed")
            assert failed.status == "failed"
            assert failed.attempts == 2
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()
