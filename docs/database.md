# Database

PostgreSQL stores operational and domain state. pgvector stores embeddings.

## Core entities

Workflows, tickets, requirements, scenarios, test cases, validation results, automation plans, code changes, execution results, approvals, prompt versions, workflow events, job leases.

## Conventions

- SQLAlchemy async models + repositories / unit of work
- Alembic migrations (enable `vector` extension in initial migration)
- No secrets in the database
- Immutable approval audit records
- Optimistic concurrency on workflow updates where required

## Local

```bash
docker compose up postgres -d
make migrate
```

Connection: `DATABASE_URL` / `VECTOR_DB_URL` (see `.env.example`).
