# Configuration

## Catalog (`catalog/qa-catalog.yaml`)

Versioned org/project/repo/platform map (seeded from tbo-qa-agents). Secrets never live here.

- `azure_org` / `azure_project` — Azure DevOps identity for work items and repos
- `repositories` — clone/PR allowlist (merged with `qa_repos` + component test repos)
- `platforms` — brand registry
- `components` — routing from `dev_repo` → surface / product / knowledge pack

Override path with `QA_CATALOG_PATH`.

## Knowledge packs (`knowledge/`)

Curated product truth (`<product>.yaml` + optional `<product>.md`). Loaded as retrieval context when vector RAG is deferred.

## Automation profiles (`automation-profiles/`)

Select a profile name when creating a workflow (UI field **Automation Profile**).
The worker loads the matching YAML and resolves allowlisted validation/execution commands from it.

## Secrets (`.env`)

See [`.env.example`](../.env.example). Prefer `CURSOR_API_KEY` + optional `AZURE_DEVOPS_PAT`.
Local development can authenticate to Azure DevOps via `az login` / DefaultAzureCredential.

Preflight: `python -m backend.app.cli doctor`
