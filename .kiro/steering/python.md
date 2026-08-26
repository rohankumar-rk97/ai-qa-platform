---
inclusion: fileMatch
fileMatchPattern: ['backend/**/*.py', 'tests/**/*.py', 'evaluation/**/*.py']
---

# Python Standards

- Python 3.12+, type hints everywhere, `mypy --strict` friendly
- Prefer `async/await`; always handle rejections and cancellation
- Use Pydantic v2 models for API and agent I/O; `extra="forbid"` on domain models
- Dependency injection via FastAPI `Depends` / constructors; keep routes thin
- Structured logging with `structlog`; never log secrets, tokens, or PII
- Config from environment via `pydantic-settings`; validate at startup
- Prefer `Path` over string paths; use parameterized SQL / ORM only

```python
# BAD
async def create(data: dict): ...

# GOOD
async def create(payload: CreateWorkflowRequest, service: WorkflowService = Depends(...)) -> WorkflowResponse:
    return await service.create(payload)
```
