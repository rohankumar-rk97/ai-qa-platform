# Architecture

## Overview

The AI QA Engineering Platform is a **modular monolith** that converts Azure DevOps work items into reviewed test cases and validated Azure Repos pull requests.

```text
React UI → FastAPI → Services → Postgres job lease → Workflow worker
                                              ↓
                                        LangGraph orchestrator
                              ┌───────────────┼───────────────┐
                           Agents          Tools          Retrieval
                              │               │               │
                         LLMProvider    ADO/Git/Exec     pgvector
```

## Principles

| Layer | Responsibility | Must not |
| --- | --- | --- |
| API | HTTP, auth, validation | Business logic, LLM calls |
| Services | Use-cases, persistence | Direct Azure SDK sprawl |
| Workflows | Graph topology, interrupts | Prompt text, raw shell |
| Agents | Reasoning + structured I/O | HTTP, Git, shell, DB writes |
| Tools | External I/O behind protocols | Unvalidated shell |
| Retrieval | Knowledge access | Agent-specific prompts |
| LLM | Provider abstraction | Business rules |

## Technology

- Backend: Python 3.12, FastAPI, LangGraph, Pydantic v2, SQLAlchemy async, Alembic
- AI: Azure OpenAI (structured outputs), embeddings abstraction
- Data: PostgreSQL + pgvector
- Frontend: React + TypeScript + Vite
- Infra: Docker Compose, structured JSON logging

## Extension points

Future capabilities (RCA, defect generation, regression selection, etc.) plug in as additional agents/tools/workflow subgraphs without changing domain contracts or the API shell.
