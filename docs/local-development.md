# Local development

## Prerequisites

- Docker / Docker Compose
- Python 3.12+, [uv](https://github.com/astral-sh/uv)
- Node.js 22+

## Bootstrap

```bash
cp .env.example .env
make install
make migrate
make dev          # docker compose up --build
```

Or split processes:

```bash
make backend      # uvicorn with reload
make frontend     # Vite dev server on :5173
```

## Useful targets

| Target | Purpose |
| --- | --- |
| `make test` | Backend pytest + frontend vitest |
| `make lint` | ruff, mypy, eslint |
| `make format` | ruff + prettier |
| `make evaluate` | Offline evaluation harness |

## API / UI

- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/health
- UI: http://localhost:5173
- `VITE_API_URL` defaults to `http://localhost:8000`
