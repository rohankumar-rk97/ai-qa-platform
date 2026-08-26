"""LLM-as-judge evaluator for subjective quality dimensions.

Uses a secondary LLM call to score agent outputs on dimensions that
cannot be measured with deterministic set-overlap metrics:
  - Relevance: is the output relevant to the input context?
  - Coherence: is the output internally consistent and well-structured?
  - Completeness: does the output fully address the input requirements?
  - Groundedness: is the output grounded in the provided input (no hallucination)?

The judge prompt is loaded from `backend/app/prompts/templates/eval_judge/`
or falls back to an inline default. The judge itself uses the same
LLMProvider protocol as production agents.
"""

from __future__ import annotations

import json
from typing import Any

import structlog
from backend.app.llm.provider import LLMProvider
from backend.app.models.common import StrictModel
from pydantic import Field

from evaluation.live.models import AgentTarget, EvalMetric

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Judge output schema
# ---------------------------------------------------------------------------


class JudgeDimension(StrictModel):
    """A single quality dimension scored by the judge."""

    dimension: str
    score: float = Field(ge=0.0, le=1.0)
    reasoning: str = Field(min_length=1, max_length=2000)


class JudgeVerdict(StrictModel):
    """Structured output from the LLM judge."""

    dimensions: list[JudgeDimension] = Field(min_length=1)
    overall_score: float = Field(ge=0.0, le=1.0)
    summary: str = Field(min_length=1, max_length=2000)


# ---------------------------------------------------------------------------
# Default judge prompt (used when no prompt template file exists)
# ---------------------------------------------------------------------------

_DEFAULT_SYSTEM_PROMPT = """\
You are an expert QA evaluation judge. Your task is to evaluate the quality \
of an AI agent's output by scoring it on multiple dimensions.

You will receive:
1. The agent type and what it is supposed to do
2. The input that was provided to the agent
3. The agent's predicted output
4. Optionally, the expected (ground-truth) output for reference

Score each dimension from 0.0 (worst) to 1.0 (best). Be rigorous but fair.
Provide concise reasoning for each score.
"""

_DEFAULT_USER_TEMPLATE = """\
## Agent Type
{agent_type}

## Agent Description
{agent_description}

## Input Provided
```json
{input_json}
```

## Agent Output (Predicted)
```json
{predicted_json}
```

## Expected Output (Ground Truth)
{expected_section}

## Evaluation Dimensions
Score each of the following:

1. **relevance** (0.0-1.0): Is the output directly relevant to the input? \
Does it address what was asked?
2. **coherence** (0.0-1.0): Is the output internally consistent, \
well-structured, and logically sound?
3. **completeness** (0.0-1.0): Does the output fully cover all aspects of \
the input requirements? Are there gaps?
4. **groundedness** (0.0-1.0): Is every claim in the output grounded in the \
input context? Are there hallucinated or invented facts?

Provide your verdict as structured JSON.
"""

# Agent descriptions for the judge prompt.
_AGENT_DESCRIPTIONS: dict[AgentTarget, str] = {
    AgentTarget.REQUIREMENT: (
        "Extracts structured requirements, acceptance criteria, business rules, "
        "and test scenarios from a ticket description."
    ),
    AgentTarget.TEST_SCENARIO: (
        "Generates diverse test scenarios covering functional, negative, boundary, "
        "and integration cases from structured requirements."
    ),
    AgentTarget.TEST_CASE: (
        "Produces detailed test cases with steps, expected results, priorities, "
        "and test data from scenarios and requirements."
    ),
    AgentTarget.INDEPENDENT_REVIEW: (
        "Reviews generated test cases for coverage gaps, quality issues, "
        "duplicates, and provides pass/fail verdict with recommendations."
    ),
    AgentTarget.DEDUPLICATION: (
        "Compares generated test cases against existing test registry entries "
        "to identify duplicates, extensions, and supersede opportunities."
    ),
    AgentTarget.AUTOMATION_CANDIDACY: (
        "Scores test cases for automation suitability and recommends the "
        "appropriate automation approach (UI, API, hybrid, manual, defer)."
    ),
}


# ---------------------------------------------------------------------------
# LLM Judge
# ---------------------------------------------------------------------------


class LLMJudge:
    """Uses a secondary LLM call to score agent outputs on subjective dimensions.

    The judge is independent of the agent being evaluated — it uses the same
    LLMProvider protocol but can target a different model (e.g., GPT-4o for
    judging GPT-4o-mini agent outputs).
    """

    def __init__(
        self,
        provider: LLMProvider,
        *,
        system_prompt: str | None = None,
        user_template: str | None = None,
    ) -> None:
        self._provider = provider
        self._system_prompt = system_prompt or _DEFAULT_SYSTEM_PROMPT
        self._user_template = user_template or _DEFAULT_USER_TEMPLATE

    async def evaluate(
        self,
        *,
        agent_target: AgentTarget,
        input_data: dict[str, Any],
        predicted: dict[str, Any],
        expected: dict[str, Any] | None = None,
    ) -> list[EvalMetric]:
        """Run the judge and return scored metrics.

        Args:
            agent_target: Which agent produced the output.
            input_data: The input given to the agent.
            predicted: The agent's actual output.
            expected: Optional ground-truth for reference.

        Returns:
            List of EvalMetric with judge_ prefix on dimension names.
        """
        expected_section = (
            f"```json\n{_safe_json(expected)}\n```"
            if expected
            else "No ground-truth reference available."
        )

        user_prompt = self._user_template.format(
            agent_type=agent_target.value,
            agent_description=_AGENT_DESCRIPTIONS.get(agent_target, "AI QA agent"),
            input_json=_safe_json(input_data),
            predicted_json=_safe_json(predicted),
            expected_section=expected_section,
        )

        try:
            verdict = await self._provider.generate(
                system_prompt=self._system_prompt,
                user_prompt=user_prompt,
                output_type=JudgeVerdict,
                metadata={"agent": "eval_judge", "target": agent_target.value},
            )
        except Exception as exc:
            logger.error(
                "judge_evaluation_failed",
                agent_target=agent_target.value,
                error=str(exc),
            )
            return []

        metrics: list[EvalMetric] = []
        for dim in verdict.dimensions:
            metrics.append(EvalMetric(
                name=f"judge_{dim.dimension}",
                score=dim.score,
                details=dim.reasoning,
            ))
        metrics.append(EvalMetric(
            name="judge_overall",
            score=verdict.overall_score,
            details=verdict.summary,
        ))

        return metrics


def _safe_json(data: Any, *, max_chars: int = 8000) -> str:
    """Serialize data to JSON, truncating if too large for the judge prompt."""
    text = json.dumps(data, indent=2, default=str)
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return text[:max_chars] + f"\n... [{omitted} chars truncated]"
