---
inclusion: fileMatch
fileMatchPattern: ['backend/app/workflows/**/*.py', 'backend/app/workers/**/*.py']
---

# Workflows

- State is `QAWorkflowState` (Pydantic); no ad-hoc dictionaries
- Conditional edges for validation, approval, and fix loops
- Every loop must have a configurable maximum; exceed → `BLOCKED` / fail closed
- Human gates use LangGraph interrupts/checkpoints (pre-automation, pre-PR)
- Persist node events with `workflow_id`, `ticket_id`, `node`, status, duration, model, token usage
- Resume from the failed/interrupted node; do not re-fetch ADO unless required
- Worker leases jobs from Postgres; API must remain thin and durable
