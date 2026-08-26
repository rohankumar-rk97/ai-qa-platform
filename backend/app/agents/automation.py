from backend.app.agents.base import StructuredAgent
from backend.app.agents.schemas import AutomationPlanBatch, CodeChangeBatch
from backend.app.llm.provider import LLMProvider
from backend.app.models.automation import AutomationPlan, CodeChange
from backend.app.models.testcase import TestCase
from backend.app.models.validation import CodeValidationResult
from backend.app.prompts.loader import PromptLoader

# Maximum characters of diff context to include per file for code validation.
# The LLM only needs a representative snippet to judge correctness — not the full diff.
_MAX_DIFF_SNIPPET_CHARS = 800


class AutomationPlanningAgent:
    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider, prompts, prompt_name="automation_plan", output_type=AutomationPlanBatch
        )

    async def run(
        self,
        *,
        workflow_id: str,
        test_cases: list[TestCase],
        automation_profile: str,
    ) -> list[AutomationPlan]:
        return (
            await self._agent.run(
                {
                    "test_cases": test_cases,
                    "automation_profile": automation_profile,
                },
                workflow_id=workflow_id,
            )
        ).plans


class AutomationGenerationAgent:
    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="automation_generation",
            output_type=CodeChangeBatch,
        )

    async def run(
        self,
        *,
        workflow_id: str,
        plans: list[AutomationPlan],
        repository_context: str,
        validation_feedback: list[str],
        automation_profile: str = "",
        dom_context: str = "",
    ) -> list[CodeChange]:
        return (
            await self._agent.run(
                {
                    "plans": plans,
                    "repository_context": repository_context,
                    "validation_feedback": validation_feedback,
                    "automation_profile": automation_profile,
                    "dom_context": dom_context,
                },
                workflow_id=workflow_id,
            )
        ).changes


class CodeValidationAgent:
    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="code_validation",
            output_type=CodeValidationResult,
        )

    async def run(
        self,
        *,
        workflow_id: str,
        plans: list[AutomationPlan],
        changes: list[CodeChange],
        deterministic_result: CodeValidationResult,
    ) -> CodeValidationResult:
        return await self._agent.run(
            {
                "plans": plans,
                "changes": _summarize_changes_for_validation(changes),
                "deterministic_result": deterministic_result,
            },
            workflow_id=workflow_id,
        )


def _summarize_changes_for_validation(changes: list[CodeChange]) -> str:
    """Produce a compact summary of code changes for the validation agent.

    The LLM reviews correctness/safety/testability — it needs file paths, change
    types, rationale, and a representative diff snippet per file. Sending the
    full unified diff (often 100KB+) wastes tokens and risks truncation.
    """
    parts: list[str] = []
    for change in changes:
        diff_snippet = change.unified_diff[:_MAX_DIFF_SNIPPET_CHARS]
        if len(change.unified_diff) > _MAX_DIFF_SNIPPET_CHARS:
            omitted = len(change.unified_diff) - _MAX_DIFF_SNIPPET_CHARS
            diff_snippet += f"\n... [{omitted} chars truncated]"
        parts.append(
            f"- path: {change.path}\n"
            f"  change_type: {change.change_type.value}\n"
            f"  lines_added: {change.lines_added}\n"
            f"  lines_removed: {change.lines_removed}\n"
            f"  rationale: {change.rationale}\n"
            f"  diff_snippet: |\n"
            + "\n".join(f"    {line}" for line in diff_snippet.splitlines())
        )
    return "\n".join(parts)
