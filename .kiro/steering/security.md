---
inclusion: always
---

# Security

- Secrets only from env / approved secret stores; never hardcode or commit `.env`
- Entra JWT auth in staging/production; local auth-bypass only when `APP_ENV` is development/test
- Validate all external inputs; allowlist repositories and command types
- Never: `LLM → raw shell`. Path: `ExecutionRequest → CommandValidator → allowlisted template → Executor`
- Protect `main`/`master`; branch format `ai-qa/<ticket-id>-<slug>`
- Code change paths must be repository-relative (no `..`, absolute, or `~`)
- Log security events; never log PATs, API keys, tokens, or PII
- RBAC-ready: check roles before approve/reject/create-pr operations
