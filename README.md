# AI QA Engineering Platform

A modular, human-in-the-loop AI platform that converts Azure DevOps work items into
reviewed test cases and validated pull requests. LLM agents generate test scenarios and
automation code; humans review and approve at gates before PRs are created.

## Architecture

Modular monolith with clear layer separation:

| Layer | Path | Responsibility |
|-------|------|----------------|
| API | `backend/app/api/` | Thin FastAPI routes — auth, validation, status codes |
| Services | `backend/app/services/` | Business orchestration, persistence coordination |
| Workflows | `backend/app/workflows/` | LangGraph state graphs, routing, interrupts, bounded loops |
| Agents | `backend/app/agents/` | LLM reasoning nodes with structured Pydantic I/O |
| Tools | `backend/app/tools/` | External system integrations (ADO, Git, execution sandbox) |
| Retrieval | `backend/app/retrieval/` | Chunking, embeddings, pgvector store |
| LLM | `backend/app/llm/` | Provider protocol (litellm — agents never import SDK directly) |
| Models | `backend/app/models/` | Pydantic domain contracts |

External prompts live under `backend/app/prompts/templates/`.

## Tech Stack

**Backend:** Python 3.12+, FastAPI, LangGraph, Pydantic v2, SQLAlchemy (async), Alembic, structlog, litellm

**Frontend:** React 19, TypeScript, Vite, Monaco Editor, XY Flow

**Infrastructure:** PostgreSQL 16 + pgvector, Docker Compose (4 services)

**LLM providers** (switch via env vars, no code changes):
OpenAI · Azure OpenAI · Anthropic · Ollama · DeepSeek · Together AI · Google Vertex

## Quick Start

```bash
# 1. Clone and install
make install            # creates .venv, installs backend + frontend deps

# 2. Configure
cp .env.example .env
# Set LLM_MODEL and LLM_API_KEY (see .env.example for provider examples)

# 3. Preflight check
python -m backend.app.cli doctor

# 4. Run
make dev                # docker compose up --build
```

- API docs: http://localhost:8000/docs
- Frontend: http://localhost:5173

## Configuration

| File | Purpose |
|------|---------|
| `.env` | Secrets, LLM provider, database URL, feature flags |
| `config/catalog/qa-catalog.yaml` | Org/project/repo map, repository allowlist, component routing |
| `config/knowledge/` | Product knowledge packs (YAML + markdown) used as retrieval context |
| `config/automation-profiles/` | Execution profiles: language, framework, validation commands |

### Key Environment Variables

| Variable | Description |
|----------|-------------|
| `LLM_MODEL` | litellm model string (e.g. `openai/gpt-4o`, `anthropic/claude-sonnet-4-20250514`) |
| `LLM_API_KEY` | API key for the configured provider |
| `APP_ENV` | `development` / `test` / `staging` / `production` |
| `AZURE_DEVOPS_PAT` | Optional — local dev can use `az login` instead |
| `DATABASE_URL` | PostgreSQL connection (default: `postgresql+asyncpg://aiqa:aiqa@postgres:5432/aiqa`) |
| `FIGMA_ACCESS_TOKEN` | Optional — enables design context extraction |

See `.env.example` for the full reference.

## Docker Services

```
docker-compose.yml
├── postgres   — pgvector/pgvector:pg16, DB: aiqa
├── backend    — FastAPI (port 8000), runs Alembic on start
├── worker     — Durable workflow worker (leases jobs, executes LangGraph graphs)
└── frontend   — React app via nginx (port 5173)
```

## Makefile Targets

| Target | Description |
|--------|-------------|
| `make install` | Create venv, install backend (editable + dev deps), install frontend deps |
| `make dev` | `docker compose up --build` |
| `make backend` | Run uvicorn with reload (local, no Docker) |
| `make frontend` | Run Vite dev server |
| `make migrate` | Run Alembic migrations |
| `make test` | Run pytest + vitest |
| `make lint` | ruff check + mypy + eslint |
| `make format` | ruff format + prettier |
| `make evaluate` | Run evaluation suite |

## Workflows

The main QA workflow pipeline:

```
Fetch work item → Extract requirement → Generate test scenarios → Generate test cases
→ Independent review → ✋ Human approval → Automation planning → Code generation
→ Code validation → Test execution → Git commit → ✋ Human approval → PR creation
```

Split-phase execution is also supported:
- **Phase 1** — Requirement → test cases → Excel export
- **Phase 2** — Excel import → automation code → PR

## API Overview

All routes under `/api/v1`:

| Endpoint | Description |
|----------|-------------|
| `POST /workflows` | Create workflow from ticket ID |
| `GET /workflows/{id}/progress` | Structured progress timeline |
| `GET /workflows/{id}/test-cases` | Generated test cases |
| `GET /workflows/{id}/diff` | Unified diff of generated code |
| `POST /workflows/{id}/approve` | Approve at human gate |
| `POST /workflows/{id}/reject` | Reject at human gate |
| `POST /workflows/{id}/create-pr` | Create pull request |
| `GET /api/v1/runs/{id}/stream` | SSE streaming for real-time events |
| `GET /health` | Database health check |

Full interactive docs at `/docs` when the API is running.

## Agents

| Agent | Purpose |
|-------|---------|
| Requirement | Extracts structured requirements from work items |
| RequirementValidation | Validates requirement completeness |
| TestScenario | Generates test scenarios |
| TestCase | Generates detailed test cases |
| IndependentReview | Reviews generated test cases |
| AutomationPlanning | Plans automation approach |
| AutomationGeneration | Generates automation code (Playwright/API) |
| CodeValidation | Validates generated code |
| AutomationCandidacy | Determines automation eligibility |
| Deduplication | Checks for duplicate tests |
| RegressionSelection | Selects regression tests |

## Development

```bash
# Run backend locally (requires postgres running)
make backend

# Run frontend dev server
make frontend

# Run tests
make test

# Lint and type-check
make lint

# Format code
make format
```

### CLI

```bash
python -m backend.app.cli doctor   # Preflight: validates LLM, catalog, ADO auth, TLS
```

## Documentation

Detailed docs live in `docs/`:

- [Architecture](docs/architecture.md)
- [Local Development](docs/local-development.md)
- [Security](docs/security.md)
- [LLM Configuration](docs/llm-configuration.md)
- [Database](docs/database.md)
- [Deployment](docs/deployment.md)
- [Observability](docs/observability.md)
- [Retrieval](docs/retrieval.md)
- [Tools](docs/tools.md)
- [Workflows](docs/workflow.md)
- [Agents](docs/agents.md)
- [Evaluation](docs/evaluation.md)
- [Extending](docs/extending.md)
