"""Regression Selection workflow.

A lightweight LangGraph that takes a code diff, loads the test registry,
and uses the RegressionSelectionAgent to determine which existing tests
should be included in a targeted regression run.

Graph:
  START → parse_diff → load_registry → select_tests → END
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from inspect import isawaitable
from logging import getLogger
from pathlib import Path
from typing import Any, TypedDict

import yaml
from langchain_core.runnables import Runnable, RunnableLambda
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from backend.app.agents.regression_selection import RegressionSelectionAgent
from backend.app.core.constants import WorkflowStatus
from backend.app.core.exceptions import WorkflowCancelledError
from backend.app.core.observability import (
    bind_workflow_context,
    emit_event,
    reset_workflow_context,
    sanitize_error,
    start_timer,
)
from backend.app.models.regression import (
    ChangedFile,
    DiffContext,
    RegistryTestEntry,
    RegressionCandidate,
    RegressionSelectionResult,
)

_log = getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────────
# Workflow State
# ──────────────────────────────────────────────────────────────────────────────


class RegressionSelectionState(TypedDict, total=False):
    """Workflow state for regression selection."""

    workflow_id: str
    repository: str
    source_ref: str
    target_ref: str
    diff_text: str
    status: WorkflowStatus

    # Parsed from diff
    diff_context: DiffContext | None

    # Loaded from registry
    registry_tests: list[RegistryTestEntry]

    # Agent output
    selection_result: RegressionSelectionResult | None
    recommended_tests: list[RegressionCandidate]


class StateUpdate(TypedDict, total=False):
    status: WorkflowStatus
    diff_context: DiffContext | None
    registry_tests: list[RegistryTestEntry]
    selection_result: RegressionSelectionResult | None
    recommended_tests: list[RegressionCandidate]


# ──────────────────────────────────────────────────────────────────────────────
# Node Implementations
# ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class RegressionSelectionConfig:
    """Configuration for the regression selection workflow."""

    registry_root: Path
    """Path to config/knowledge/test_registry/ directory."""

    max_tests_to_evaluate: int = 500
    """Maximum number of registry tests to send to the LLM."""


class RegressionSelectionNodes:
    """Node implementations for the Regression Selection workflow."""

    def __init__(
        self,
        agent: RegressionSelectionAgent,
        config: RegressionSelectionConfig,
    ) -> None:
        self._agent = agent
        self._config = config

    async def parse_diff(self, state: RegressionSelectionState) -> StateUpdate:
        """Parse the raw diff text into structured DiffContext.

        Extracts changed files, affected components, and organizes
        the diff for LLM consumption.
        """
        diff_text = state.get("diff_text", "")
        repository = state.get("repository", "")
        source_ref = state.get("source_ref", "")
        target_ref = state.get("target_ref", "main")

        changed_files = _parse_unified_diff(diff_text)
        affected_components = _infer_components(changed_files)

        # Truncate diff for LLM context (keep first 50K chars).
        truncated_diff = diff_text[:50_000]
        if len(diff_text) > 50_000:
            truncated_diff += f"\n\n... [TRUNCATED: {len(diff_text) - 50_000:,} chars omitted]"

        diff_context = DiffContext(
            repository=repository,
            source_ref=source_ref,
            target_ref=target_ref,
            changed_files=changed_files,
            diff_text=truncated_diff,
            affected_components=affected_components,
        )

        return {
            "diff_context": diff_context,
            "status": WorkflowStatus.RUNNING,
        }

    async def load_registry(self, state: RegressionSelectionState) -> StateUpdate:
        """Load test entries from the test registry YAML files.

        Reads all domain YAML files from the registry root and flattens
        them into RegistryTestEntry objects for agent consumption.
        """
        registry_root = self._config.registry_root
        if not registry_root.is_dir():
            _log.warning(
                "Test registry directory not found: %s",
                registry_root,
                extra={"workflow_id": state.get("workflow_id", "")},
            )
            return {"registry_tests": []}

        entries: list[RegistryTestEntry] = []

        for yaml_file in sorted(registry_root.glob("*.yaml")):
            if yaml_file.name.startswith("_"):
                # Skip schema/meta files like _schema.yaml.
                continue

            try:
                raw = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError) as exc:
                _log.warning(
                    "Failed to load registry file %s: %s", yaml_file.name, exc
                )
                continue

            if not isinstance(raw, dict):
                continue

            domain = raw.get("domain", yaml_file.stem)
            test_files = raw.get("test_files", [])

            for test_file in test_files:
                if not isinstance(test_file, dict):
                    continue
                file_path = test_file.get("path", "")
                class_name = test_file.get("class_name", "")
                page_objects = test_file.get("page_objects_used", [])

                for case in test_file.get("cases", []):
                    if not isinstance(case, dict):
                        continue
                    method = case.get("method", "")
                    entries.append(
                        RegistryTestEntry(
                            test_id=f"{file_path}::{method}",
                            title=case.get("title", method),
                            file_path=file_path,
                            class_name=class_name,
                            method_name=method,
                            domain=domain,
                            surface=case.get("surface", "ui"),
                            markers=case.get("markers", []),
                            stability=case.get("stability", "stable"),
                            covers=case.get("covers", []),
                            keywords=case.get("keywords", []),
                            page_objects_used=page_objects,
                        )
                    )

        # Cap at max to avoid LLM context overflow.
        if len(entries) > self._config.max_tests_to_evaluate:
            # Prioritize: prefer stable tests and those in affected domains.
            diff_context = state.get("diff_context")
            affected = set(diff_context.affected_components) if diff_context else set()
            entries.sort(
                key=lambda e: (
                    0 if e.domain in affected else 1,
                    0 if e.stability == "stable" else 1,
                ),
            )
            entries = entries[: self._config.max_tests_to_evaluate]

        return {"registry_tests": entries}

    async def select_tests(self, state: RegressionSelectionState) -> StateUpdate:
        """Run the regression selection agent to score and recommend tests."""
        diff_context = state.get("diff_context")
        registry_tests = state.get("registry_tests", [])
        workflow_id = state.get("workflow_id", "")

        if diff_context is None:
            _log.error("No diff_context available for regression selection")
            return {
                "status": WorkflowStatus.FAILED,
                "selection_result": None,
                "recommended_tests": [],
            }

        if not registry_tests:
            _log.info(
                "No registry tests to evaluate",
                extra={"workflow_id": workflow_id},
            )
            result = RegressionSelectionResult(
                candidates=[],
                summary="No tests in the registry to evaluate.",
                total_tests_evaluated=0,
                tests_recommended=0,
            )
            return {
                "status": WorkflowStatus.COMPLETED,
                "selection_result": result,
                "recommended_tests": [],
            }

        result = await self._agent.run(
            workflow_id=workflow_id,
            diff_context=diff_context,
            registry_tests=registry_tests,
        )

        recommended = [c for c in result.candidates if c.recommended]

        _log.info(
            "Regression selection complete",
            extra={
                "workflow_id": workflow_id,
                "total_evaluated": result.total_tests_evaluated,
                "tests_recommended": len(recommended),
                "domains_covered": result.coverage_domains,
            },
        )

        return {
            "status": WorkflowStatus.COMPLETED,
            "selection_result": result,
            "recommended_tests": recommended,
        }


# ──────────────────────────────────────────────────────────────────────────────
# Diff Parsing Helpers
# ──────────────────────────────────────────────────────────────────────────────

_DIFF_FILE_PATTERN = re.compile(r"^diff --git a/(.+?) b/(.+?)$", re.MULTILINE)
_HUNK_HEADER_PATTERN = re.compile(r"^@@\s*-(\d+)(?:,(\d+))?\s*\+(\d+)(?:,(\d+))?\s*@@")


def _parse_unified_diff(diff_text: str) -> list[ChangedFile]:
    """Parse a unified diff into ChangedFile objects."""
    if not diff_text.strip():
        return []

    files: list[ChangedFile] = []
    file_diffs = _DIFF_FILE_PATTERN.split(diff_text)

    # Skip the first element (text before first diff header).
    # Pattern gives groups: (old_path, new_path, diff_content, ...)
    index = 1
    while index + 2 < len(file_diffs):
        old_path = file_diffs[index]
        new_path = file_diffs[index + 1]
        content = file_diffs[index + 2] if index + 2 < len(file_diffs) else ""

        # Determine change type.
        if old_path == "/dev/null":
            change_type = "added"
            path = new_path
        elif new_path == "/dev/null":
            change_type = "deleted"
            path = old_path
        elif old_path != new_path:
            change_type = "renamed"
            path = new_path
        else:
            change_type = "modified"
            path = new_path

        # Count added/removed lines.
        lines_added = content.count("\n+") - content.count("\n+++")
        lines_removed = content.count("\n-") - content.count("\n---")

        # Build a brief summary of what changed (function defs, class names).
        summary = _summarize_diff_content(content)

        files.append(
            ChangedFile(
                path=path,
                change_type=change_type,
                diff_summary=summary,
                lines_added=max(0, lines_added),
                lines_removed=max(0, lines_removed),
            )
        )
        index += 3

    return files


def _summarize_diff_content(content: str) -> str:
    """Extract a brief summary of changed functions/classes from diff content."""
    summaries: list[str] = []

    # Look for Python function/class definitions in added lines.
    for line in content.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            stripped = line[1:].strip()
            if stripped.startswith("def ") or stripped.startswith("class "):
                name = stripped.split("(")[0].split(":")[0]
                if name not in summaries:
                    summaries.append(name)
            elif stripped.startswith("async def "):
                name = stripped.split("(")[0]
                if name not in summaries:
                    summaries.append(name)

    return "; ".join(summaries[:10])


def _infer_components(changed_files: list[ChangedFile]) -> list[str]:
    """Infer affected components/domains from file paths."""
    components: set[str] = set()

    for file in changed_files:
        parts = Path(file.path).parts
        # Look for domain-like directory names.
        for part in parts:
            # Skip generic directory names.
            if part in {"tests", "apps", "pages", "src", "lib", "utils", "common", "core"}:
                continue
            # Skip file extensions.
            if "." in part:
                continue
            # Skip very short names (single chars, etc.).
            if len(part) < 3:
                continue
            components.add(part)

    return sorted(components)


# ──────────────────────────────────────────────────────────────────────────────
# Observed node wrapper (same pattern as automation_execution)
# ──────────────────────────────────────────────────────────────────────────────

CancellationCheck = Callable[[str], Awaitable[None]]
NodeCallable = Callable[[RegressionSelectionState], StateUpdate | Awaitable[StateUpdate]]


def _observed_node(
    name: str,
    function: NodeCallable,
    *,
    cancellation_check: CancellationCheck | None = None,
) -> Runnable[RegressionSelectionState, Any]:
    """Wraps a node function with observability and cancellation support."""

    async def invoke(state: RegressionSelectionState) -> StateUpdate:
        started_at = start_timer()
        token = bind_workflow_context(
            workflow_id=state.get("workflow_id", ""),
            ticket_id="",
            node=name,
        )
        try:
            if cancellation_check is not None:
                await cancellation_check(state.get("workflow_id", ""))
            value = function(state)
            result = await value if isawaitable(value) else value
        except WorkflowCancelledError as exc:
            emit_event(
                "workflow.node.completed",
                started_at=started_at,
                status="cancelled",
                error=sanitize_error(exc),
            )
            raise
        except Exception as exc:
            _log.error(
                "Node %s failed: %s",
                name,
                exc,
                exc_info=True,
            )
            emit_event(
                "workflow.node.completed",
                started_at=started_at,
                status="error",
                error=sanitize_error(exc),
            )
            raise
        else:
            emit_event("workflow.node.completed", started_at=started_at, status="success")
            return result
        finally:
            reset_workflow_context(token)

    return RunnableLambda(invoke)


# ──────────────────────────────────────────────────────────────────────────────
# Graph Builder
# ──────────────────────────────────────────────────────────────────────────────


def build_regression_selection_workflow(
    *,
    agent: RegressionSelectionAgent,
    config: RegressionSelectionConfig,
    checkpointer: BaseCheckpointSaver[str] | None = None,
    cancellation_check: CancellationCheck | None = None,
) -> CompiledStateGraph:  # type: ignore[type-arg]
    """Build and compile the Regression Selection workflow graph.

    Graph: START → parse_diff → load_registry → select_tests → END
    """
    nodes = RegressionSelectionNodes(agent, config)

    def observe(name: str, function: NodeCallable) -> Runnable[RegressionSelectionState, Any]:
        return _observed_node(name, function, cancellation_check=cancellation_check)

    graph = StateGraph(RegressionSelectionState)

    # Register nodes.
    graph.add_node("parse_diff", observe("parse_diff", nodes.parse_diff))
    graph.add_node("load_registry", observe("load_registry", nodes.load_registry))
    graph.add_node("select_tests", observe("select_tests", nodes.select_tests))

    # Edges.
    graph.add_edge(START, "parse_diff")
    graph.add_edge("parse_diff", "load_registry")
    graph.add_edge("load_registry", "select_tests")
    graph.add_edge("select_tests", END)

    return graph.compile(checkpointer=checkpointer)
