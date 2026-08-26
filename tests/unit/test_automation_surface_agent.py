from collections.abc import Mapping
from typing import cast

from backend.app.agents.qa import AutomationSurfaceAgent
from backend.app.agents.schemas import AutomationSurfaceDecision
from backend.app.catalog.models import Component
from backend.app.llm.provider import LLMProvider, StructuredOutputT
from backend.app.prompts.loader import PromptLoader
from backend.app.services.repository_resolver import RepositoryCandidate
from backend.app.services.ticket_repository import _decide_surface
from backend.app.tools.azure_devops import WorkItem
from backend.app.tools.work_item_git import LinkedGitArtifact


class StubProvider:
    def __init__(self, ui_required: bool) -> None:
        self.ui_required = ui_required
        self.user_prompt = ""

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_type: type[StructuredOutputT],
        metadata: Mapping[str, str] | None = None,
    ) -> StructuredOutputT:
        self.user_prompt = user_prompt
        return cast(
            StructuredOutputT,
            output_type.model_validate(
                {"ui_required": self.ui_required, "reason": "stub", "confidence": 0.9}
            ),
        )


class FailingProvider:
    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        output_type: type[StructuredOutputT],
        metadata: Mapping[str, str] | None = None,
    ) -> StructuredOutputT:
        raise RuntimeError("provider unavailable")


def _work_item() -> WorkItem:
    return WorkItem(
        id=163410,
        revision=1,
        work_item_type="User Story",
        title="Agency search by account code",
        state="Active",
        description="Add account code filter to the on-behalf agency search endpoint.",
        acceptance_criteria=["Search returns agencies matching the account code"],
    )


def _candidates() -> list[RepositoryCandidate]:
    def candidate(surface: str, dev_repo: str, test_repo: str) -> RepositoryCandidate:
        return RepositoryCandidate(
            artifact=LinkedGitArtifact(kind="commit", identifier="abc", url="vstfs:///x"),
            component=Component.model_validate(
                {
                    "dev_repo": dev_repo,
                    "product": "travel_gpt",
                    "surface": surface,
                    "test_repo": test_repo,
                }
            ),
        )

    return [
        candidate("api", "TTL-TBOHV2/voya-backend", "TTL-QA/tbo-api-automation"),
        candidate("ui", "TTL-TBOHV2/voya-frontend", "TTL-QA/tbo-playwright-automation"),
    ]


async def test_agent_returns_structured_surface_decision() -> None:
    provider = StubProvider(ui_required=True)
    agent = AutomationSurfaceAgent(cast(LLMProvider, provider), PromptLoader())

    decision = await agent.run(
        ticket_id="163410",
        ticket="Ticket text",
        candidates=["api: voya-backend -> TTL-QA/tbo-api-automation"],
    )

    assert isinstance(decision, AutomationSurfaceDecision)
    assert decision.ui_required is True
    assert "Ticket text" in provider.user_prompt


async def test_decide_surface_uses_agent_judgement() -> None:
    provider = cast(LLMProvider, StubProvider(ui_required=True))
    agent = AutomationSurfaceAgent(provider, PromptLoader())

    ui_required, reason = await _decide_surface(agent, _work_item(), _candidates())

    assert ui_required is True
    assert reason == "stub"


async def test_decide_surface_defaults_to_api_without_agent() -> None:
    ui_required, reason = await _decide_surface(None, _work_item(), _candidates())

    assert ui_required is False
    assert "API automation" in reason


async def test_decide_surface_degrades_to_api_when_agent_fails() -> None:
    agent = AutomationSurfaceAgent(cast(LLMProvider, FailingProvider()), PromptLoader())

    ui_required, reason = await _decide_surface(agent, _work_item(), _candidates())

    assert ui_required is False
    assert "API automation" in reason
