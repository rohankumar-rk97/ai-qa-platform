from collections.abc import Mapping

from pydantic import BaseModel

from backend.app.core.observability import emit_event, sanitize_error, start_timer
from backend.app.llm.provider import LLMProvider
from backend.app.prompts.loader import PromptLoader


class StructuredAgent[OutputT: BaseModel]:
    def __init__(
        self,
        provider: LLMProvider,
        prompts: PromptLoader,
        *,
        prompt_name: str,
        output_type: type[OutputT],
        prompt_version: str = "v1",
    ) -> None:
        self._provider = provider
        self._prompt = prompts.load(prompt_name, prompt_version)
        self._output_type = output_type

    async def run(
        self,
        inputs: Mapping[str, object],
        *,
        workflow_id: str,
        ticket_id: str | None = None,
    ) -> OutputT:
        started_at = start_timer()
        system, user = self._prompt.render(**inputs)
        try:
            result = await self._provider.generate(
                system_prompt=system,
                user_prompt=user,
                output_type=self._output_type,
                metadata={
                    "workflow_id": workflow_id,
                    "ticket_id": ticket_id or "",
                    "agent": self._prompt.name,
                    "prompt_version": self._prompt.version,
                },
            )
        except Exception as exc:
            emit_event(
                "agent.completed",
                started_at=started_at,
                status="error",
                workflow_id=workflow_id,
                ticket_id=ticket_id,
                agent=self._prompt.name,
                error=sanitize_error(exc),
            )
            raise
        emit_event(
            "agent.completed",
            started_at=started_at,
            status="success",
            workflow_id=workflow_id,
            ticket_id=ticket_id,
            agent=self._prompt.name,
        )
        return result
