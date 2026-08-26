# Workflow

## Primary graph

```text
START → Fetch ticket → Retrieve knowledge → Analyze requirement
  → Generate scenarios → Generate test cases → Validate test cases
  → (fail: improve, bounded) → Human approval
  → (reject/request_changes: regenerate, bounded)
  → Automation planning → Repository analysis → Code generation
  → Code validation → (fail: fix, bounded) → Test execution
  → Execution analysis → Git branch → Human PR approval → Create PR → END
```

## Status values

`queued`, `running`, `waiting_approval`, `approved`, `rejected`, `blocked`, `failed`, `completed`, `cancelled`

## Stop / cancel

Operators can stop a workflow mid-flight via `POST /api/v1/workflows/{id}/cancel` (UI: **Stop workflow**).

- Allowed while `queued`, `running`, `waiting_approval`, or `approved`
- Marks the workflow `cancelled`, cancels queued/running jobs, and records `workflow.cancelled`
- The worker cooperatively exits between nodes; an in-flight LLM/command step may finish the current node before stopping
- Terminal statuses (`completed`, `failed`, `blocked`, `rejected`, `cancelled`) cannot be cancelled again

## Human gates

1. **Pre-automation** — review requirement, scenarios, test cases, validation scores
2. **Pre-PR** — review plan, diff, validation, execution results

Decisions: `approve` | `reject` | `request_changes`

## Bounds

- `MAX_WORKFLOW_RETRIES` — designer/reviewer improvement loop (default 2). After the budget,
  the graph escalates to human approval when test cases exist rather than hard-blocking
- `MAX_CODE_FIX_ATTEMPTS` — code fix loop (default 3)
- Hard `blocked` only when a loop exhausts with nothing useful to show the operator

## Latency notes

Nearly all wall time is Cursor LLM calls. Structured agents run with `tools=[]` so the model
cannot explore the workspace while emitting JSON. Prefer `CURSOR_MODEL=composer-2.5` over
`auto` when you want more predictable latency.
## Recovery

Workflows checkpoint after each node. Resume from the interrupted/failed node; do not re-fetch Azure DevOps unless the ticket artifact is missing.
