"""Deduplication agent for Phase 1 test generation workflow.

Compares generated test cases against the test registry to identify
duplicates, extensions, and supersede opportunities. Uses GPT-4o-mini
for semantic similarity at the intent level — does NOT compare titles
literally, but rather what behavior is being verified.
"""

from backend.app.agents.base import StructuredAgent
from backend.app.agents.schemas import DeduplicationBatch
from backend.app.llm.provider import LLMProvider
from backend.app.models.deduplication import DeduplicationResult
from backend.app.models.test_generation import RegistryEntry
from backend.app.models.testcase import TestCase
from backend.app.prompts.loader import PromptLoader


class DeduplicationAgent:
    """Compares generated test cases against the existing test registry.

    Uses semantic intent comparison (not literal title matching) to detect:
    - Fully duplicate coverage
    - Partial overlap that could extend existing tests
    - Cases where new tests supersede weaker/outdated existing tests
    """

    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="deduplication",
            output_type=DeduplicationBatch,
        )

    async def run(
        self,
        *,
        workflow_id: str,
        test_cases: list[TestCase],
        registry_entries: list[RegistryEntry],
    ) -> list[DeduplicationResult]:
        """Compare test cases against registry and return dedup verdicts.

        Args:
            workflow_id: Current workflow identifier for observability.
            test_cases: Generated test cases to check for duplication.
            registry_entries: Existing tests from the test registry.

        Returns:
            One DeduplicationResult per input test case.
        """
        return (
            await self._agent.run(
                {
                    "test_cases": test_cases,
                    "registry_entries": registry_entries,
                },
                workflow_id=workflow_id,
            )
        ).results
