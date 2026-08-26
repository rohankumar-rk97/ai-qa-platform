"""Automation candidacy agent for Phase 1 test generation workflow.

Evaluates each generated test case against a weighted scoring rubric to
decide whether and how to automate it. Uses GPT-4o-mini with structured
output for cost efficiency — the scoring rubric is embedded in the prompt.
"""

from backend.app.agents.base import StructuredAgent
from backend.app.agents.schemas import CandidacyBatch
from backend.app.llm.provider import LLMProvider
from backend.app.models.candidacy import AutomationCandidacyResult
from backend.app.models.deduplication import DeduplicationResult
from backend.app.models.test_generation import RegistryEntry
from backend.app.models.testcase import TestCase
from backend.app.prompts.loader import PromptLoader


class AutomationCandidacyAgent:
    """Scores each test case for automation suitability.

    Applies a weighted rubric considering: test type, priority, determinism,
    feature stability, existing page objects, dedup status, and ROI signals.
    Produces a recommendation per test case (automate_ui, automate_api,
    automate_hybrid, extend_existing, manual_only, or defer).
    """

    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="automation_candidacy",
            output_type=CandidacyBatch,
        )

    async def run(
        self,
        *,
        workflow_id: str,
        test_cases: list[TestCase],
        dedup_results: list[DeduplicationResult],
        registry_entries: list[RegistryEntry],
        automation_profile: str,
    ) -> list[AutomationCandidacyResult]:
        """Score test cases for automation candidacy.

        Args:
            workflow_id: Current workflow identifier for observability.
            test_cases: Generated test cases to evaluate.
            dedup_results: Deduplication verdicts (used as negative signal for duplicates).
            registry_entries: Existing tests (to identify reusable page objects).
            automation_profile: Target framework profile (e.g., python-pytest-playwright-voya).

        Returns:
            One AutomationCandidacyResult per input test case.
        """
        return (
            await self._agent.run(
                {
                    "test_cases": test_cases,
                    "dedup_results": dedup_results,
                    "registry_entries": registry_entries,
                    "automation_profile": automation_profile,
                },
                workflow_id=workflow_id,
            )
        ).results
