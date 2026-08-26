"""Requirement Validation Agent.

Compares code changes (commit diffs) against ticket requirements and
acceptance criteria. Flags discrepancies where code doesn't match the
requirement, identifies extra/unrelated changes, and reports acceptance
criteria that are not fully addressed by the diff.
"""

from __future__ import annotations

from backend.app.agents.base import StructuredAgent
from backend.app.llm.provider import LLMProvider
from backend.app.models.regression import DiffContext
from backend.app.models.requirement import Requirement
from backend.app.models.requirement_validation import RequirementValidationResult
from backend.app.prompts.loader import PromptLoader
from backend.app.tools.azure_devops import WorkItem


class RequirementValidationAgent:
    """Judge whether linked code changes align with the ticket requirement.

    Inputs:
        - The work item (title, description, acceptance criteria)
        - The parsed requirement analysis
        - The diff context (changed files, commit messages)

    Output:
        - RequirementValidationResult with discrepancies, criteria gaps, and
          an overall alignment judgement.
    """

    def __init__(self, provider: LLMProvider, prompts: PromptLoader) -> None:
        self._agent: StructuredAgent[RequirementValidationResult] = StructuredAgent(
            provider,
            prompts,
            prompt_name="requirement_validation",
            output_type=RequirementValidationResult,
        )

    async def run(
        self,
        *,
        workflow_id: str,
        ticket_id: str,
        work_item: WorkItem,
        requirement: Requirement,
        diff_context: DiffContext,
    ) -> RequirementValidationResult:
        """Run the requirement-vs-code validation.

        Args:
            workflow_id: Workflow run identifier for observability.
            ticket_id: Azure DevOps work item ID.
            work_item: Full work item with description and acceptance criteria.
            requirement: Structured requirement analysis produced earlier in
                the workflow.
            diff_context: Code changes extracted from linked commits/PRs.

        Returns:
            Structured validation result with discrepancies, criteria gaps,
            and recommendations.
        """
        return await self._agent.run(
            {
                "work_item": _summarize_work_item(work_item),
                "requirement": requirement,
                "diff_context": diff_context,
            },
            workflow_id=workflow_id,
            ticket_id=ticket_id,
        )


def _summarize_work_item(work_item: WorkItem) -> str:
    """Render the work item fields relevant for requirement validation."""
    parts = [
        f"Title: {work_item.title}",
        f"Type: {work_item.work_item_type}",
        f"State: {work_item.state}",
    ]
    if work_item.description:
        parts.append(f"Description:\n{work_item.description}")
    if work_item.acceptance_criteria:
        criteria = "\n".join(f"  - {item}" for item in work_item.acceptance_criteria)
        parts.append(f"Acceptance Criteria:\n{criteria}")
    if work_item.tags:
        parts.append(f"Tags: {', '.join(work_item.tags)}")
    return "\n".join(parts)
