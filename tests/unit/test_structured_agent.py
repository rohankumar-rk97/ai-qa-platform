from collections.abc import Mapping
from pathlib import Path
from typing import cast

from backend.app.agents.base import StructuredAgent
from backend.app.llm.provider import StructuredOutputT
from backend.app.prompts.loader import PromptLoader
from pydantic import BaseModel


class Output(BaseModel):
    value: str


class FakeProvider:
    metadata: Mapping[str, str] | None = None

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_type: type[StructuredOutputT],
        metadata: Mapping[str, str] | None = None,
    ) -> StructuredOutputT:
        assert system_prompt == "System"
        assert user_prompt == "hello"
        self.metadata = metadata
        return cast(StructuredOutputT, output_type.model_validate({"value": "ok"}))


async def test_agent_uses_prompt_file_and_propagates_version(tmp_path: Path) -> None:
    prompt_dir = tmp_path / "agent"
    prompt_dir.mkdir()
    (prompt_dir / "v1.yaml").write_text(
        "name: agent\nversion: v1\nsystem: System\nuser: '{message}'\n",
        encoding="utf-8",
    )
    provider = FakeProvider()
    agent = StructuredAgent(
        provider, PromptLoader(tmp_path), prompt_name="agent", output_type=Output
    )

    result = await agent.run({"message": "hello"}, workflow_id="wf-1")

    assert result == Output(value="ok")
    assert provider.metadata == {
        "workflow_id": "wf-1",
        "ticket_id": "",
        "agent": "agent",
        "prompt_version": "v1",
    }
