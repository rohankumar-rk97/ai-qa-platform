# Observability

The API and workflow worker emit JSON events through an exporter-neutral `ObservabilitySink`.
`OBSERVABILITY_MODE=structured_log` is the default; use `noop` to disable emission. A future
OpenTelemetry adapter can implement the sink protocol without adding an exporter dependency to
the application.

## Event contract

Agent, LLM, workflow-node, and job completion events include:

- `workflow_id`, `ticket_id`, `node`, and `agent` when known
- UTC `timestamp`, monotonic `duration`, and `status`
- `model` and `token_usage`; both are explicitly `null` when the provider cannot expose them
- a sanitized `error` containing only the exception class and a generic message

Azure structured-output calls retain the raw response envelope only long enough to extract model
and token metadata. Prompts and generated output are never included in telemetry.

## Session log (per workflow)

The worker mirrors workflow-scoped events into the `workflow_events` table, so each workflow has
its own timeline without needing container logs. The workflow detail page renders it as
**Session log**, and it is available directly:

```bash
curl -s "http://localhost:8000/api/v1/workflows/<id>/events?limit=200" | jq
```

- `limit` defaults to 200 and accepts 1–1000; the newest slice is returned oldest-first
- Persisted event types are `workflow.node.completed`, `workflow.job.completed`,
  `agent.completed`, and `llm.completed`, alongside the lifecycle rows (`workflow.created`,
  `workflow.failed`, `workflow.cancelled`, …)
- The UI filters to **Workflow steps** by default because one step also emits a model and an
  agent event; switch to **Everything** to see per-call timings, or **Problems only** to jump to
  failures
- Recording is best-effort and buffered: it never blocks a workflow, and under sustained
  database pressure the oldest buffered events are dropped rather than queued without bound

Payloads carry `node`, `status`, `duration_ms`, and a sanitized `error` — never prompts, ticket
content, or generated code.

## Why another ticket appears to run

The worker claims the oldest ready job across **all** workflows, one at a time. Creating a
workflow does not jump the queue: earlier jobs, including retries of older workflows still
within `max_attempts`, run first. Container logs therefore interleave several tickets, which can
look like the wrong ticket was picked up. Each workflow only ever reads its own ticket — confirm
with the session log, which is scoped to one workflow, or:

```bash
docker compose exec postgres psql -U aiqa -d aiqa -c \
  "select status, count(*) from jobs where status in ('queued','running') group by status;"
```

## Tracing a slow or stuck workflow

1. **UI** — open the workflow detail page. It polls every 5s and shows `Current node` from
   `GET /api/v1/workflows/{id}/status` (`current_node` / `status_message` in workflow state), plus
   the **Session log** panel described above.
2. **Status API**
   ```bash
   curl -s http://localhost:8000/api/v1/workflows/<id>/status | jq
   curl -s http://localhost:8000/api/v1/workflows/<id>/events | jq
   ```
3. **Worker logs** (node + LLM timings across every workflow the process is handling)
   ```bash
   docker compose logs -f worker | grep <workflow_id>
   ```
   Look for `workflow.node.completed`, `llm.completed`, and `agent.completed`. Long gaps with no
   new events usually mean Cursor/`auto` is still answering. An `error` on a node plus retries
   means the job is failing and being re-attempted, not hanging.

   `workflow.node.completed` carries a `status`:

   | status | meaning |
   | --- | --- |
   | `success` | node produced its state update |
   | `interrupted` | node suspended the graph at a human gate; expected, not a failure |
   | `cancelled` | an operator stopped the workflow |
   | `error` | node raised; the job will be re-attempted up to `MAX_WORKFLOW_RETRIES` |

   A node that repeats `success` on `generate_test_cases` → `review_test_cases` is the bounded
   regeneration loop, not a stall. After `MAX_WORKFLOW_RETRIES` (default 2) the graph escalates
   to human approval with the review findings when test cases exist — it only hard-blocks when
   there are no cases to show. Read `test_validation` on the workflow for `invalid_tests` and
   `recommendations`.
4. **Jobs table**
   ```bash
   docker compose exec postgres psql -U aiqa -d aiqa -c \
     "select job_type,status,attempts,error,lease_owner,updated_at from jobs where workflow_id='<id>';"
   ```
5. **Stop** — use **Stop workflow** on the detail page if you need to change inputs and re-run.

LLM nodes commonly take 15–40s each on `CURSOR_MODEL=auto`. Three failed retries of the early
graph can look like a multi-minute stall.

## Correlation

The API accepts a safe `X-Request-ID` value and returns it on the response. Missing, oversized, or
unsafe values are replaced with a generated ID. Request logs contain method and path, but omit
query strings, headers, request bodies, and response bodies.

## Recovery

Workers use stable workflow IDs as LangGraph checkpoint thread IDs. Job retries use leases and
bounded exponential backoff. Persisting workflow results is idempotent per job ID, so replay after
a post-commit worker failure does not duplicate artifacts or progress events.

## Data handling

Do not add prompts, ticket content, generated source, credentials, PII, command stdout/stderr, or
raw exception messages to logs or event attributes. Exporters must apply access controls,
retention limits, and transport encryption appropriate for production telemetry.
