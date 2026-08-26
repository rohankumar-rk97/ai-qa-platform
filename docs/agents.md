# Agents

Agents perform reasoning only. Tools and services handle I/O.

| Agent | Input | Output |
| --- | --- | --- |
| Requirement | Work item fields + context | `Requirement` |
| Test design | Requirement + knowledge | `TestScenario[]` |
| Test case | Scenarios + requirement | `TestCase[]` |
| Test validation (reviewer) | Cases + requirement + existing cases | `TestCaseValidationResult` |
| Automation planning | Approved cases + repo analysis | `AutomationPlan[]` |
| Automation generation | Plan + retrieved code | `CodeChange[]` |
| Code validation | Changes + profile commands | `CodeValidationResult` |

## Rules

- Never invent missing requirements; use `unknown` / uncertainty fields
- Every scenario/case maps to requirement IDs
- Reviewer is independent — must not rubber-stamp the designer
- Prompts live under `backend/app/prompts/<agent>/` with version tracking
- Structured LLM output via Pydantic response models

## How to add an agent

1. Add package under `backend/app/agents/<name>/`
2. Add prompts under `backend/app/prompts/<name>/`
3. Define I/O Pydantic models (reuse domain models when possible)
4. Wire a LangGraph node that calls the agent through a service
5. Add unit tests with mocked `LLMProvider`
