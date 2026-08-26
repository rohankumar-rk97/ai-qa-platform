# LLM Abstraction

```python
class LLMProvider(Protocol):
    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_type: type[T],
        metadata: Mapping[str, str] | None = None,
    ) -> T: ...
```

## Cursor (primary)

- [`CursorStructuredProvider`](../backend/app/llm/cursor.py) implements `LLMProvider`
- Uses the Cursor SDK (`Agent.prompt` with explicit `local.cwd`, `mode="agent"`, `tools=[]`)
- Default model is `auto` (Cursor selects); override with `CURSOR_MODEL` (e.g. `composer-2.5` for lower latency)
- Structured agents intentionally disable the built-in toolset (`tools=[]`). Leaving tools on lets
  the agent explore the workspace and routinely turns a 20–40s JSON reply into multi-minute runs
- Asks for JSON matching the Pydantic schema (compact, not pretty-printed), then parses a fenced or raw JSON object
- Sync SDK calls run in `asyncio.to_thread` for the async worker
- Requires `CURSOR_API_KEY` only when a live workflow is composed (not for API boot)
- `setting_sources=[]` so project skills/rules do not alter structured JSON replies

## Azure OpenAI (optional / deferred)

- [`AzureOpenAIStructuredProvider`](../backend/app/llm/azure_openai.py) remains for optional use
- Embeddings / vector RAG are deferred; live composition uses `NullEmbedder` and product knowledge packs

## Prompts

Externalized under `backend/app/prompts/templates/`. Prompt versions are persisted with workflow events.

## How to add an LLM provider

1. Implement `LLMProvider`
2. Wire it in [`composition.py`](../backend/app/composition.py)
3. Keep agents dependent only on the protocol
