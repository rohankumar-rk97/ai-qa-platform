.PHONY: install dev backend frontend test lint format evaluate evaluate-live migrate
install:
	python3 -m venv .venv
	.venv/bin/python -m pip install -e ".[dev]"
	npm --prefix frontend install
dev:
	docker compose up --build
backend:
	.venv/bin/uvicorn backend.app.main:app --reload
frontend:
	npm --prefix frontend run dev
migrate:
	.venv/bin/alembic upgrade head
test:
	.venv/bin/pytest
	npm --prefix frontend test -- --run
lint:
	.venv/bin/ruff check backend tests evaluation
	.venv/bin/mypy backend/app
	npm --prefix frontend run lint
format:
	.venv/bin/ruff format backend tests evaluation
	.venv/bin/ruff check --fix backend tests evaluation
	npm --prefix frontend run format
evaluate:
	.venv/bin/python -m evaluation.run
evaluate-live:
	.venv/bin/python -m evaluation.live
