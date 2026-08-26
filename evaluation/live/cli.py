"""CLI entrypoint for live agent evaluation.

Usage:
    python -m evaluation.live.cli [OPTIONS]

Examples:
    # Run all agents with default v1 prompt
    python -m evaluation.live.cli

    # Compare v1 vs v2 for requirement agent only
    python -m evaluation.live.cli --agents requirement --versions v1,v2

    # Run without LLM judge (faster, deterministic metrics only)
    python -m evaluation.live.cli --no-judge

    # Custom dataset path
    python -m evaluation.live.cli --datasets ./my_fixtures
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import structlog
from backend.app.core.config import Settings
from backend.app.prompts.loader import PromptLoader

from evaluation.live.judge import LLMJudge
from evaluation.live.models import AgentTarget, EvalRunConfig, EvalRunSummary
from evaluation.live.runner import AgentFactory, LiveEvalRunner

logger = structlog.get_logger(__name__)

REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"


def _build_provider(settings: Settings) -> object:
    """Construct the LLMProvider based on available settings.

    Prefers the universal provider (litellm-based) if llm_model is set,
    otherwise falls back to Azure OpenAI.
    """
    if settings.llm_model:
        from backend.app.llm.universal import UniversalLLMProvider

        return UniversalLLMProvider.from_settings(settings)
    from backend.app.llm.azure_openai import AzureOpenAIStructuredProvider

    return AzureOpenAIStructuredProvider.from_settings(settings)


def _build_judge_provider(settings: Settings) -> object:
    """Construct a separate provider for the LLM judge.

    Uses the same config as the main provider. In production you might
    point this at a stronger model (e.g., GPT-4o judging GPT-4o-mini).
    """
    return _build_provider(settings)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="evaluation.live",
        description="Run live agent evaluation against test fixtures.",
    )
    parser.add_argument(
        "--agents",
        type=str,
        default=None,
        help=(
            "Comma-separated list of agents to evaluate. "
            f"Options: {', '.join(t.value for t in AgentTarget)}. "
            "Default: all agents."
        ),
    )
    parser.add_argument(
        "--versions",
        type=str,
        default="v1",
        help="Comma-separated prompt versions to compare. Default: v1",
    )
    parser.add_argument(
        "--datasets",
        type=str,
        default=None,
        help="Path to datasets directory. Default: evaluation/datasets/live/",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Max concurrent agent invocations. Default: 4",
    )
    parser.add_argument(
        "--no-judge",
        action="store_true",
        help="Disable LLM-as-judge scoring (faster, deterministic metrics only).",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output report path. Default: evaluation/reports/live-<timestamp>.json",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logging.",
    )
    return parser.parse_args(argv)


def _resolve_agents(agents_str: str | None) -> list[AgentTarget]:
    """Parse agent targets from CLI argument."""
    if agents_str is None:
        return list(AgentTarget)
    targets: list[AgentTarget] = []
    for name in agents_str.split(","):
        name = name.strip()
        try:
            targets.append(AgentTarget(name))
        except ValueError:
            print(f"Error: Unknown agent target '{name}'", file=sys.stderr)
            print(f"Valid options: {', '.join(t.value for t in AgentTarget)}", file=sys.stderr)
            sys.exit(1)
    return targets


def _write_report(summary: EvalRunSummary, output_path: Path) -> None:
    """Write evaluation report to JSON file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report = summary.model_dump(mode="json")
    output_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"Wrote report: {output_path}")

    # Also write/update latest symlink.
    latest = output_path.parent / "live-latest.json"
    latest.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"Updated: {latest}")


def _print_summary(summary: EvalRunSummary) -> None:
    """Print human-readable summary to stdout."""
    duration = (summary.completed_at - summary.started_at).total_seconds()
    print("\n" + "=" * 60)
    print(f"Live Evaluation Report: {summary.run_id}")
    print("=" * 60)
    print(f"  Duration:     {duration:.1f}s")
    print(f"  Total cases:  {summary.total_cases}")
    print(f"  Failed cases: {summary.failed_cases}")
    print(f"  Agents:       {', '.join(a.value for a in summary.config.agents)}")
    print(f"  Versions:     {', '.join(summary.config.prompt_versions)}")
    print()

    if summary.metric_averages:
        print("Metric Averages:")
        print("-" * 40)
        for name, score in sorted(summary.metric_averages.items()):
            bar = "█" * int(score * 20) + "░" * (20 - int(score * 20))
            print(f"  {name:<30} {bar} {score:.4f}")
    else:
        print("  No metrics collected.")
    print()


async def _run(args: argparse.Namespace) -> int:
    """Async main logic."""
    settings = Settings()

    # Build LLM provider.
    provider = _build_provider(settings)
    prompts = PromptLoader()

    # Build config.
    agents = _resolve_agents(args.agents)
    versions = [v.strip() for v in args.versions.split(",")]
    datasets_path = args.datasets

    config = EvalRunConfig(
        agents=agents,
        prompt_versions=versions,
        dataset_path=datasets_path,
        concurrency=args.concurrency,
        judge_enabled=not args.no_judge,
    )

    # Build factory and optional judge.
    factory = AgentFactory(provider, prompts)
    judge: LLMJudge | None = None
    if not args.no_judge:
        judge_provider = _build_judge_provider(settings)
        judge = LLMJudge(judge_provider)

    datasets_root = Path(datasets_path) if datasets_path else None

    # Run evaluation.
    runner = LiveEvalRunner(
        config=config,
        agent_factory=factory,
        judge=judge,
        datasets_root=datasets_root,
    )
    summary = await runner.run()

    # Output results.
    _print_summary(summary)

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = REPORTS_DIR / f"live-{stamp}.json"
    _write_report(summary, output_path)

    return 1 if summary.failed_cases > 0 else 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = _parse_args(argv)

    if args.verbose:
        structlog.configure(
            wrapper_class=structlog.make_filtering_bound_logger(0),
        )

    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
