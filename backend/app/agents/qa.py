from backend.app.agents.base import StructuredAgent
from backend.app.agents.schemas import (
    AutomationSurfaceDecision,
    ScenarioBatch,
    TestCaseBatch,
)
from backend.app.llm.provider import LLMProvider
from backend.app.models.attachment import AttachmentContext
from backend.app.models.common import KnowledgeItem
from backend.app.models.requirement import Requirement
from backend.app.models.testcase import TestCase, TestScenario
from backend.app.models.validation import TestCaseValidationResult
from backend.app.prompts.loader import PromptLoader


class RequirementAgent:
    def __init__(
        self, provider: LLMProvider, prompts: PromptLoader, *, prompt_version: str = "v1"
    ) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="requirement",
            output_type=Requirement,
            prompt_version=prompt_version,
        )
        self._version = prompt_version

    async def run(
        self,
        *,
        workflow_id: str,
        ticket_id: str,
        ticket: str,
        context: list[KnowledgeItem],
        attachment_context: AttachmentContext | None = None,
    ) -> Requirement:
        inputs: dict[str, object] = {
            "ticket_id": ticket_id,
            "ticket": ticket,
            "context": context,
        }
        # v2 prompt includes attachment context; v1 does not
        if self._version != "v1":
            inputs["attachment_context"] = (
                _format_attachment_context(attachment_context)
                if attachment_context
                else "No design documents or attachments available."
            )
        return await self._agent.run(
            inputs,
            workflow_id=workflow_id,
            ticket_id=ticket_id,
        )


def _format_attachment_context(ctx: AttachmentContext) -> str:
    """Format attachment context as readable text for the LLM prompt."""
    parts: list[str] = []

    # Parsed documents (PDF/Word)
    for doc in ctx.parsed_documents:
        if doc.extracted_text:
            header = f"### Document: {doc.filename} ({doc.content_type})"
            parts.append(f"{header}\n{doc.extracted_text}")
        elif doc.parse_errors:
            parts.append(
                f"### Document: {doc.filename} (could not extract text: "
                f"{'; '.join(doc.parse_errors)})"
            )

    # Figma designs
    for design in ctx.figma_designs:
        header = f"### Figma Design: {design.file_name}"
        sections: list[str] = [header]

        if design.frames:
            sections.append("**Screens/Frames:**")
            for frame in design.frames:
                frame_line = f"  - {frame.name}"
                if frame.children_names:
                    frame_line += f" (elements: {', '.join(frame.children_names[:15])})"
                sections.append(frame_line)
                if frame.text_layers:
                    for text in frame.text_layers[:10]:
                        sections.append(f"    - Text: \"{text}\"")

        if design.components:
            sections.append("**Components:**")
            for comp in design.components[:20]:
                desc = f" — {comp.description}" if comp.description else ""
                sections.append(f"  - {comp.name}{desc}")

        if design.annotations:
            sections.append("**Design Annotations (unresolved comments):**")
            for ann in design.annotations[:10]:
                sections.append(f"  - {ann}")

        parts.append("\n".join(sections))

    if not parts:
        return "No design documents or attachments available."

    return "\n\n".join(parts)


class AutomationSurfaceAgent:
    """Chooses API vs UI coverage when a ticket's commits span both automation repos."""

    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="automation_surface",
            output_type=AutomationSurfaceDecision,
        )

    async def run(
        self,
        *,
        ticket_id: str,
        ticket: str,
        candidates: list[str],
    ) -> AutomationSurfaceDecision:
        return await self._agent.run(
            {"ticket": ticket, "candidates": candidates},
            # Runs before a workflow row exists, so the ticket is the correlation key.
            workflow_id=f"ticket-{ticket_id}",
            ticket_id=ticket_id,
        )


class TestScenarioAgent:
    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider, prompts, prompt_name="test_scenarios", output_type=ScenarioBatch
        )

    async def run(
        self,
        *,
        workflow_id: str,
        requirement: Requirement,
        context: list[KnowledgeItem] | None = None,
    ) -> list[TestScenario]:
        return (
            await self._agent.run(
                {"requirement": requirement, "context": context or []},
                workflow_id=workflow_id,
            )
        ).scenarios


class TestCaseAgent:
    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider, prompts, prompt_name="test_cases", output_type=TestCaseBatch
        )

    async def run(
        self,
        *,
        workflow_id: str,
        requirement: Requirement,
        scenarios: list[TestScenario],
        feedback: list[str],
    ) -> list[TestCase]:
        return (
            await self._agent.run(
                {
                    "requirement": requirement,
                    "scenarios": scenarios,
                    "feedback": feedback,
                },
                workflow_id=workflow_id,
            )
        ).test_cases


class IndependentReviewAgent:
    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="independent_review",
            output_type=TestCaseValidationResult,
        )

    async def run(
        self,
        *,
        workflow_id: str,
        requirement: Requirement,
        scenarios: list[TestScenario],
        test_cases: list[TestCase],
    ) -> TestCaseValidationResult:
        return await self._agent.run(
            {
                "requirement": requirement,
                "scenarios": scenarios,
                "test_cases": test_cases,
            },
            workflow_id=workflow_id,
        )
