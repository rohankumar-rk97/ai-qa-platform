from collections.abc import Mapping

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import AzureChatOpenAI

from backend.app.core.config import Settings
from backend.app.core.observability import emit_event, sanitize_error, start_timer
from backend.app.llm.provider import StructuredOutputT


class AzureOpenAIStructuredProvider:
    def __init__(self, chat_model: BaseChatModel, *, model_name: str | None = None) -> None:
        self._chat_model = chat_model
        self._model_name = model_name

    @classmethod
    def from_settings(cls, settings: Settings) -> "AzureOpenAIStructuredProvider":
        if settings.azure_openai_endpoint is None or not settings.azure_openai_deployment:
            raise ValueError("Azure OpenAI endpoint and deployment are required")
        model = AzureChatOpenAI(
            azure_endpoint=str(settings.azure_openai_endpoint),
            azure_deployment=settings.azure_openai_deployment,
            api_key=settings.azure_openai_api_key,
            api_version="2024-08-01-preview",
            temperature=0,
            max_retries=settings.max_workflow_retries,
            timeout=settings.max_command_seconds,
        )
        return cls(model, model_name=settings.azure_openai_deployment)

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_type: type[StructuredOutputT],
        metadata: Mapping[str, str] | None = None,
    ) -> StructuredOutputT:
        started_at = start_timer()
        event_metadata = dict(metadata or {})
        runnable = self._chat_model.with_structured_output(
            output_type, method="json_schema", include_raw=True
        )
        try:
            response = await runnable.ainvoke(
                [SystemMessage(system_prompt), HumanMessage(user_prompt)],
                config={"metadata": event_metadata},
            )
            if not isinstance(response, Mapping):
                raise TypeError("Structured output response envelope is invalid")
            parsed = response.get("parsed")
            if parsed is None:
                parsing_error = response.get("parsing_error")
                if isinstance(parsing_error, BaseException):
                    raise parsing_error
                raise ValueError("Structured output parsing failed")
            raw = response.get("raw")
            model, token_usage = self._response_metadata(raw)
            result = (
                parsed if isinstance(parsed, output_type) else output_type.model_validate(parsed)
            )
        except Exception as exc:
            emit_event(
                "llm.completed",
                started_at=started_at,
                status="error",
                workflow_id=event_metadata.get("workflow_id"),
                ticket_id=event_metadata.get("ticket_id") or None,
                agent=event_metadata.get("agent"),
                model=self._model_name,
                token_usage=None,
                error=sanitize_error(exc),
            )
            raise
        emit_event(
            "llm.completed",
            started_at=started_at,
            status="success",
            workflow_id=event_metadata.get("workflow_id"),
            ticket_id=event_metadata.get("ticket_id") or None,
            agent=event_metadata.get("agent"),
            model=model,
            token_usage=token_usage,
        )
        return result

    def _response_metadata(self, raw: object) -> tuple[str | None, Mapping[str, int] | None]:
        if not isinstance(raw, AIMessage):
            return self._model_name, None
        usage = raw.usage_metadata
        token_usage = (
            {key: value for key, value in usage.items() if isinstance(value, int)}
            if usage
            else None
        )
        model = raw.response_metadata.get("model_name")
        return (str(model) if model else self._model_name), token_usage
