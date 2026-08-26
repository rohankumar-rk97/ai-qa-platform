"""Live evaluation runner — invokes agents with test fixtures and captures outputs."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from evaluation.live.models import (
    AgentTarget,
    EvalCaseResult,
    EvalMetric,
    EvalRunConfig,
    EvalRunSummary,
)

if TYPE_CHECKING:
    from evaluation.live.judge import LLMJudge

logger = structlog.get_logger(__name__)

# Map agent targets to their dataset subdirectory names.
_DATASET_DIRS: dict[AgentTarget, str] = {
    AgentTarget.REQUIREMENT: "requirement",
    AgentTarget.TEST_SCENARIO: "test_scenario",
    AgentTarget.TEST_CASE: "test_case",
    AgentTarget.INDEPENDENT_REVIEW: "independent_review",
    AgentTarget.DEDUPLICATION: "deduplication",
    AgentTarget.AUTOMATION_CANDIDACY: "automation_candidacy",
}


class LiveEvalRunner:
    """Orchestrates live agent evaluation against test fixtures.

    Loads dataset files, invokes agents via the standard StructuredAgent interface,
    collects results, and optionally runs LLM-as-judge scoring.
    """

    def __init__(
        self,
        config: EvalRunConfig,
        agent_factory: AgentFactory,
        *,
        judge: LLMJudge | None = None,
        datasets_root: Path | None = None,
    ) -> None:
        self._config = config
        self._factory = agent_factory
        self._judge = judge
        self._datasets_root = datasets_root or (
            Path(__file__).resolve().parent.parent / "datasets" / "live"
        )

    async def run(self) -> EvalRunSummary:
        """Execute the full evaluation run."""
        run_id = f"eval-{uuid.uuid4().hex[:12]}"
        started_at = datetime.now(UTC)
        results: list[EvalCaseResult] = []

        for agent_target in self._config.agents:
            for prompt_version in self._config.prompt_versions:
                cases = self._load_cases(agent_target)
                if not cases:
                    logger.warning(
                        "no_cases_found",
                        agent=agent_target.value,
                        prompt_version=prompt_version,
                    )
                    continue

                # Run cases with bounded concurrency.
                semaphore = asyncio.Semaphore(self._config.concurrency)
                tasks = [
                    self._eval_case(
                        agent_target, prompt_version, case, semaphore
                    )
                    for case in cases
                ]
                batch_results = await asyncio.gather(*tasks, return_exceptions=True)
                for result in batch_results:
                    if isinstance(result, BaseException):
                        logger.error("eval_case_exception", error=str(result))
                        continue
                    results.append(result)

        completed_at = datetime.now(UTC)
        metric_averages = _compute_averages(results)

        summary = EvalRunSummary(
            run_id=run_id,
            config=self._config,
            started_at=started_at,
            completed_at=completed_at,
            total_cases=len(results),
            failed_cases=sum(1 for r in results if r.error is not None),
            results=results,
            metric_averages=metric_averages,
        )
        logger.info(
            "eval_run_completed",
            run_id=run_id,
            total_cases=summary.total_cases,
            failed_cases=summary.failed_cases,
            duration_s=(completed_at - started_at).total_seconds(),
        )
        return summary

    async def _eval_case(
        self,
        agent_target: AgentTarget,
        prompt_version: str,
        case: dict[str, Any],
        semaphore: asyncio.Semaphore,
    ) -> EvalCaseResult:
        """Evaluate a single case: invoke agent, score output, optionally judge."""
        async with semaphore:
            case_id = case.get("id", "unknown")
            start_ms = time.perf_counter() * 1000

            try:
                agent = self._factory.create(agent_target, prompt_version)
                predicted = await agent.invoke(case["input"])
                latency_ms = time.perf_counter() * 1000 - start_ms

                # Score against expected output.
                metrics = score_output(
                    agent_target, case.get("expected", {}), predicted
                )

                # Optional LLM-as-judge scoring.
                if self._judge and self._config.judge_enabled:
                    judge_metrics = await self._judge.evaluate(
                        agent_target=agent_target,
                        input_data=case["input"],
                        predicted=predicted,
                        expected=case.get("expected"),
                    )
                    metrics.extend(judge_metrics)

                return EvalCaseResult(
                    case_id=case_id,
                    agent_name=agent_target.value,
                    prompt_version=prompt_version,
                    metrics=metrics,
                    predicted=predicted,
                    latency_ms=latency_ms,
                )
            except Exception as exc:
                latency_ms = time.perf_counter() * 1000 - start_ms
                logger.error(
                    "eval_case_failed",
                    case_id=case_id,
                    agent=agent_target.value,
                    error=str(exc),
                )
                return EvalCaseResult(
                    case_id=case_id,
                    agent_name=agent_target.value,
                    prompt_version=prompt_version,
                    metrics=[],
                    latency_ms=latency_ms,
                    error=str(exc),
                )

    def _load_cases(self, agent_target: AgentTarget) -> list[dict[str, Any]]:
        """Load dataset JSON files for the given agent target."""
        subdir = _DATASET_DIRS.get(agent_target, agent_target.value)
        path = self._datasets_root / subdir
        if not path.is_dir():
            return []
        cases: list[dict[str, Any]] = []
        for file in sorted(path.glob("*.json")):
            if file.name.startswith("_"):
                continue
            data = json.loads(file.read_text(encoding="utf-8"))
            cases.append(data)
        return cases


def score_output(
    agent_target: AgentTarget,
    expected: dict[str, Any],
    predicted: dict[str, Any],
) -> list[EvalMetric]:
    """Score predicted output against expected ground truth.

    Dispatches to agent-specific scoring logic.
    """
    from evaluation.live.scorers import SCORER_REGISTRY

    scorer = SCORER_REGISTRY.get(agent_target)
    if scorer is None:
        return []
    return scorer(expected, predicted)


def _compute_averages(results: list[EvalCaseResult]) -> dict[str, float]:
    """Compute average score per metric name across all results."""
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for result in results:
        if result.error:
            continue
        for metric in result.metrics:
            totals[metric.name] = totals.get(metric.name, 0.0) + metric.score
            counts[metric.name] = counts.get(metric.name, 0) + 1
    return {
        name: round(totals[name] / counts[name], 4)
        for name in sorted(totals)
        if counts[name] > 0
    }


class AgentInvoker:
    """Adapter wrapping a real agent for evaluation invocation."""

    def __init__(self, agent: Any, agent_target: AgentTarget) -> None:
        self._agent = agent
        self._target = agent_target

    async def invoke(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Invoke the underlying agent and return serializable output."""
        workflow_id = input_data.pop("workflow_id", f"eval-{uuid.uuid4().hex[:8]}")
        result = await self._agent.run(workflow_id=workflow_id, **input_data)
        # Serialize Pydantic model to dict.
        if hasattr(result, "model_dump"):
            return result.model_dump(mode="json")
        if isinstance(result, list):
            return {"items": [
                item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                for item in result
            ]}
        return {"result": result}


class AgentFactory:
    """Creates agent invokers for evaluation.

    Accepts an LLMProvider and PromptLoader to construct real agents
    with the specified prompt version.
    """

    def __init__(self, provider: Any, prompts: Any) -> None:
        self._provider = provider
        self._prompts = prompts

    def create(self, target: AgentTarget, prompt_version: str) -> AgentInvoker:
        """Instantiate the agent for the given target and prompt version."""
        from backend.app.agents.automation_candidacy import AutomationCandidacyAgent
        from backend.app.agents.deduplication import DeduplicationAgent
        from backend.app.agents.qa import (
            IndependentReviewAgent,
            RequirementAgent,
            TestCaseAgent,
            TestScenarioAgent,
        )

        agents_map: dict[AgentTarget, Any] = {
            AgentTarget.REQUIREMENT: lambda: RequirementAgent(
                self._provider, self._prompts, prompt_version=prompt_version
            ),
            AgentTarget.TEST_SCENARIO: lambda: TestScenarioAgent(
                self._provider, self._prompts
            ),
            AgentTarget.TEST_CASE: lambda: TestCaseAgent(
                self._provider, self._prompts
            ),
            AgentTarget.INDEPENDENT_REVIEW: lambda: IndependentReviewAgent(
                self._provider, self._prompts
            ),
            AgentTarget.DEDUPLICATION: lambda: DeduplicationAgent(
                self._provider, self._prompts
            ),
            AgentTarget.AUTOMATION_CANDIDACY: lambda: AutomationCandidacyAgent(
                self._provider, self._prompts
            ),
        }

        factory_fn = agents_map.get(target)
        if factory_fn is None:
            raise ValueError(f"No agent factory for target: {target.value}")
        return AgentInvoker(factory_fn(), target)
