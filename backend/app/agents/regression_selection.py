"""Regression Selection agent.

Given a code diff and test registry entries, scores each existing test
for relevance to the change and recommends a minimal regression suite.

Uses GPT-4o-mini for cost-effective semantic matching between diff
content (changed files, components, commit messages) and test coverage
descriptions from the registry.
"""

from backend.app.agents.base import StructuredAgent
from backend.app.llm.provider import LLMProvider
from backend.app.models.regression import (
    DiffContext,
    RegistryTestEntry,
    RegressionSelectionBatch,
    RegressionSelectionResult,
)
from backend.app.prompts.loader import PromptLoader


class RegressionSelectionAgent:
    """Selects relevant regression tests for a given code change.

    Evaluates each test in the registry against the diff to determine
    which tests are most likely to catch regressions introduced by the
    change. Scoring considers:
      - Direct file overlap (page objects, test targets)
      - Semantic coverage overlap (keywords, covers descriptions)
      - Component/domain affinity
      - Test stability (prefers stable tests over flaky)
      - Marker relevance (smoke/regression tests weighted higher)
    """

    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent = StructuredAgent(
            provider,
            prompts,
            prompt_name="regression_selection",
            output_type=RegressionSelectionBatch,
        )

    async def run(
        self,
        *,
        workflow_id: str,
        diff_context: DiffContext,
        registry_tests: list[RegistryTestEntry],
    ) -> RegressionSelectionResult:
        """Evaluate registry tests against a code diff and return scored recommendations.

        Args:
            workflow_id: Current workflow identifier for observability.
            diff_context: Structured representation of the code change.
            registry_tests: Flattened test entries from the test registry.

        Returns:
            RegressionSelectionResult with scored candidates and summary.
        """
        batch = await self._agent.run(
            {
                "diff_context": diff_context,
                "registry_tests": registry_tests,
            },
            workflow_id=workflow_id,
        )
        return batch.results
