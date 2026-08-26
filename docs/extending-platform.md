# Extending the platform

## Add an agent

See [agents.md](agents.md). Wire a new LangGraph node; keep tools outside the agent.

## Add a tool

See [tools.md](tools.md). Protocol first, then implementation with validation/timeouts.

## Add a workflow

1. Define/extend `QAWorkflowState`
2. Compose nodes with conditional edges and bounds
3. Register interrupts for human gates
4. Expose service methods and thin API routes
5. Add workflow tests with deterministic fixtures

## Add an LLM provider

Implement `LLMProvider`, register in factory, keep prompts external.

## Add an automation framework

Add a YAML profile under `config/automation-profiles/`:

```yaml
automation:
  language: python
  framework: pytest
  ui_framework: playwright
  architecture: page-object
validation:
  compile_command: "python -m compileall {target}"
  test_command: "pytest {target} -q"
```

Do not mix frameworks in one profile.

## Add a knowledge source

See [retrieval.md](retrieval.md). New loader → chunk → embed → retrieve with citations.
