# Deployment

## Compose (reference)

`docker compose up --build` starts `postgres`, `backend`, `worker`, and `frontend`.

- Backend runs migrations then uvicorn on `:8000`
- Worker runs `python -m backend.app.workers.workflow_worker`
- Frontend is nginx serving the Vite build on `:5173→80`

## Configuration

Inject secrets via environment or a secret manager.

**Boot (API/worker start):** `DATABASE_URL`, and in staging/production `API_AUTH_ENABLED=true` plus `AZURE_TENANT_ID` / `AZURE_CLIENT_ID`.

**Live workflows** (checked lazily when a job is composed):

- `CURSOR_API_KEY`
- Catalog at `config/catalog/qa-catalog.yaml` (org/project/repo allowlist)
- `AZURE_DEVOPS_PAT` **or**, in development/test only, host `az login` / DefaultAzureCredential
- Automation profiles under `config/automation-profiles/`

Preflight: `python -m backend.app.cli doctor`

Also set `OBSERVABILITY_MODE=structured_log` (or `noop` when telemetry is intentionally disabled).

## TLS-inspecting networks

Behind a corporate TLS proxy, builds and outbound calls fail with
`CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`.
Place the PEM roots your host trusts in `docker/certs/*.crt` (gitignored) and
rebuild; they are added to the container trust store and used by pip, requests,
and httpx. See `docker/certs/README.md`.

## Health

- Backend: `GET /health`
- Compose healthchecks on postgres and backend
- Frontend nginx healthcheck

## Notes

- Prefer managed Postgres with the `vector` extension
- Scale workers horizontally via job leases; keep API stateless
- Do not expose Postgres or worker ports publicly
- Forward structured logs to the approved telemetry backend; see [Observability](observability.md)
