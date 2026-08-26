---
inclusion: fileMatch
fileMatchPattern: ['backend/app/agents/**/*.py', 'backend/app/prompts/**/*']
---

# Agents

Agents reason; they do not call Azure DevOps, Git, shell, or databases directly.

## Contract

1. Accept typed inputs (Requirement, KnowledgeItem, AutomationPlan, …)
2. Load versioned prompts from `backend/app/prompts/`
3. Call `LLMProvider.generate(..., response_model=T)` for structured output
4. Return Pydantic models; record unknowns/uncertainty instead of inventing facts
5. Never embed raw prompts in Python source

## Naming

- Package per concern: `requirement/`, `test_design/`, `test_validation/`, `automation_planning/`, `automation_generation/`, `code_validation/`
- One primary agent class per package with a clear `run` / `ainvoke` method

## Safety

- Do not execute tools from inside agent modules
- Bound reviewer/designer and fix loops via config (`MAX_WORKFLOW_RETRIES`, `MAX_CODE_FIX_ATTEMPTS`)
