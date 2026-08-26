---
inclusion: always
---

# Architecture

Modular monolith: FastAPI + LangGraph + Pydantic + PostgreSQL/pgvector + Azure OpenAI + React.

## Layers (do not mix)

- **API** — thin routes; auth, validation, status codes only
- **Services** — business orchestration and persistence coordination
- **Workflows** — LangGraph graphs, routing, interrupts, bounded loops
- **Agents** — reasoning only; structured Pydantic I/O; no HTTP/shell/git
- **Tools** — external systems behind protocols (ADO, Git, execution)
- **Retrieval** — loaders, chunkers, embeddings, vector store abstractions
- **LLM** — provider protocol; agents never import Azure SDK directly
- **Models** — Pydantic domain contracts; avoid `dict` as workflow state

## Rules

- External prompts live under `backend/app/prompts/`, not inline Python strings
- Persist workflow state; resume from checkpoints, do not restart unless required
- Prefer reuse > extend > modify > create for automation code
- Extension points for future RCA/defect/regression features; do not implement them yet
