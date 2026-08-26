# Tools

Tools wrap external systems behind protocols. Agents never import tool implementations directly.

## Work items

```python
class WorkItemProvider(Protocol):
    async def get_work_item(self, work_item_id: str) -> WorkItem: ...
```

Implementation: `AzureDevOpsWorkItemProvider` (fields, AC, comments, links, attachment metadata).

## Repository / Git / PR

- Repository analysis and indexing (ignore `node_modules`, `target`, `dist`, `.git`, …)
- Restricted Git: branch, stage, commit, push, diff
- Azure Repos PR provider
- Protected branches: `main`, `master`
- Branch naming: `ai-qa/<ticket-id>-<slug>`
- PR target: catalog `target_branch` (defaults to `main`; must be in
  `allowed_target_branches`, default `main,master`). Env overrides
  `AZURE_REPOS_TARGET_BRANCH` / `AZURE_REPOS_ALLOWED_TARGET_BRANCHES` still work.
- Auth: `AZURE_DEVOPS_PAT`, or in development/test a Bearer token from
  DefaultAzureCredential / `az account get-access-token` (ADO resource)
- Org/project and repository allowlist come from `config/catalog/qa-catalog.yaml`
- Work items are read at organization scope, so a ticket owned by any project resolves;
  the catalog `azure_project` is only the default for project-scoped APIs (comments are
  fetched from the work item's own `System.TeamProject`)
- Creating a workflow with only an Azure work item ID resolves the repository from
  linked git commits/PRs (`vstfs:///GitHub/Commit|PullRequest/...`) via catalog
  `github_connection_id` → component → `test_repo` (manual `repository` still overrides)
- When a ticket's links span both automation repos, the `automation_surface` agent judges
  whether the change needs browser coverage. Policy is API-first: UI is chosen only when
  behaviour is browser-only (rendering, navigation, client-side validation). The agent
  reports only `ui_required`; the tie-break itself is applied in code. If the agent is
  unconfigured, times out, or fails, resolution degrades to API. The decision, the
  alternatives, and the reason are stored on the workflow under `resolved_from_git`
- PRs are reused by source/target branch when an active match exists; generated descriptions
  contain requirement, test-case, automation, validation, execution, and risk summaries without
  diffs or command logs

## Execution

```text
ExecutionRequest → CommandValidator → allowlisted template → sandboxed Executor
```

Command types: `compile`, `unit_test`, `targeted_test` (resolved from automation profile). LLM never authors raw shell.

## How to add a tool

1. Define a Protocol in `backend/app/tools/`
2. Implement behind the protocol with timeouts, retries, and input validation
3. Inject via services/workflow nodes — not agents
4. Add unit tests with mocked HTTP/filesystem
