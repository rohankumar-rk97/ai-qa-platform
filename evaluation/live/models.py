"""Pydantic models for the live evaluation framework."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EvalMetric(BaseModel):
    """A single scored metric from an evaluation run."""

    model_config = ConfigDict(extra="forbid")

    name: str
    score: float = Field(ge=0.0, le=1.0)
    details: str = ""


class EvalCaseResult(BaseModel):
    """Result of evaluating a single test fixture against an agent."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    agent_name: str
    prompt_version: str
    metrics: list[EvalMetric]
    predicted: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = Field(ge=0)
    token_usage: TokenUsage | None = None
    error: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TokenUsage(BaseModel):
    """Token consumption for a single agent invocation."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


# Fix forward reference
EvalCaseResult.model_rebuild()


class AgentTarget(StrEnum):
    """Agents available for live evaluation."""

    REQUIREMENT = "requirement"
    TEST_SCENARIO = "test_scenario"
    TEST_CASE = "test_case"
    INDEPENDENT_REVIEW = "independent_review"
    DEDUPLICATION = "deduplication"
    AUTOMATION_CANDIDACY = "automation_candidacy"


class EvalRunConfig(BaseModel):
    """Configuration for a single evaluation run."""

    model_config = ConfigDict(extra="forbid")

    agents: list[AgentTarget] = Field(default_factory=lambda: list(AgentTarget))
    prompt_versions: list[str] = Field(default_factory=lambda: ["v1"])
    dataset_path: str | None = None
    concurrency: int = Field(default=4, ge=1, le=32)
    judge_enabled: bool = True


class EvalRunSummary(BaseModel):
    """Aggregated summary of an evaluation run across all cases."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    config: EvalRunConfig
    started_at: datetime
    completed_at: datetime
    total_cases: int = Field(ge=0)
    failed_cases: int = Field(ge=0)
    results: list[EvalCaseResult]
    metric_averages: dict[str, float] = Field(default_factory=dict)
