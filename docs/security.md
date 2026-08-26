# Security

## Authentication & authorization

- Microsoft Entra JWT validation for API access
- Local principal only when `API_AUTH_ENABLED=false` and `APP_ENV` in `{development,test}`
- Staging/production refuse disabled auth or missing Entra settings
- RBAC-ready roles (e.g. `qa.admin`); gate approve/reject/create-pr

## Secrets

- Environment / secret store only
- Never log PATs, API keys, tokens, or PII
- Never log prompts, ticket content, generated source, command output, or raw exception messages
- `.env` is gitignored; ship `.env.example` without values

## Command & repository safety

- Allowlisted execution types resolved from automation profiles
- Repository allowlist via `config/catalog/qa-catalog.yaml` (optional env override `AZURE_REPOS_ALLOWED_REPOSITORIES`)
- Path containment for code changes
- No pushes to `main`/`master`
- Cursor API keys and ADO PATs never logged; prefer host-auth in local development

## Input validation

All API and tool inputs validated with Pydantic. Treat client data as untrusted.
