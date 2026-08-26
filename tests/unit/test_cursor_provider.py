from pathlib import Path
from typing import Any

from backend.app.llm.cursor import CursorStructuredProvider, _schema_instruction
from pydantic import BaseModel


class Output(BaseModel):
    value: str


def test_schema_instruction_is_compact() -> None:
    text = _schema_instruction(Output)
    assert "\n  " not in text  # no pretty-printed indent
    assert '"value"' in text


def test_cursor_provider_disables_builtin_tools(monkeypatch: object) -> None:
    """Structured JSON must not open the agent toolset — that is the main latency sink."""
    captured: dict[str, Any] = {}

    class FakeResult:
        status = "finished"
        result = '{"value": "ok"}'

    def fake_prompt(prompt: str, options: object) -> FakeResult:
        del prompt
        captured["tools"] = getattr(options, "tools", None)
        captured["mode"] = getattr(options, "mode", None)
        captured["model"] = getattr(options, "model", None)
        return FakeResult()

    class FakeAgent:
        prompt = staticmethod(fake_prompt)

    class FakeOptions:
        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    class FakeLocal:
        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    import backend.app.llm.cursor as cursor_mod

    def fake_import(name: str) -> object:
        # Intercept the lazy import inside _run_prompt.
        if name == "cursor_sdk":
            import types

            module = types.SimpleNamespace(
                Agent=FakeAgent,
                AgentOptions=FakeOptions,
                CursorAgentError=RuntimeError,
                LocalAgentOptions=FakeLocal,
            )
            return module
        raise ImportError(name)

    # Patch via injecting into the function's import by stubbing the module.
    import sys

    fake_sdk = type(sys)("cursor_sdk")
    fake_sdk.Agent = FakeAgent
    fake_sdk.AgentOptions = FakeOptions
    fake_sdk.CursorAgentError = RuntimeError
    fake_sdk.LocalAgentOptions = FakeLocal
    monkeypatch.setitem(sys.modules, "cursor_sdk", fake_sdk)

    provider = CursorStructuredProvider(api_key="test-key", model="composer-2.5", cwd=Path.cwd())
    text = provider._run_prompt("return json")  # noqa: SLF001
    assert text == '{"value": "ok"}'
    assert captured["tools"] == []
    assert captured["mode"] == "agent"
    assert captured["model"] == "composer-2.5"
    del cursor_mod
