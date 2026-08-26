"""Workspace-aware automation generation agent.

This agent is responsible for **prompt construction only**. It does not interact
with Azure DevOps, Git, or the filesystem directly. The calling service/workflow
layer handles tool orchestration (executor, workspace agent SDK calls).

Architecture:
  Agent (this module) — builds the generation prompt from plans + feedback
    ↓ returns prompt string
  Service layer — passes prompt to CursorWorkspaceAgent with the executor
    ↓
  Tool interface (AllowlistedExecutor / CursorWorkspaceAgent)
    ↓
  Git / filesystem
"""

from __future__ import annotations

import logging

from backend.app.models.automation import AutomationPlan
from backend.app.prompts.loader import PromptLoader

_log = logging.getLogger(__name__)


class WorkspaceGenerationAgent:
    """Build generation prompts for workspace-based automation code generation.

    This agent only reasons about *what* to generate. It produces a fully-rendered
    prompt string that the service layer feeds to ``CursorWorkspaceAgent``. It never
    touches the filesystem, Git, or any external tool directly.

    Args:
        prompts: Prompt loader for the generation prompt template.
        prompt_version: Version of the automation_generation prompt to use.
    """

    def __init__(
        self,
        prompts: PromptLoader,
        *,
        prompt_version: str = "v2",
    ) -> None:
        self._prompt_template = prompts.load("automation_generation", prompt_version)

    def build_prompt(
        self,
        *,
        plans: list[AutomationPlan],
        validation_feedback: list[str] | None = None,
    ) -> str:
        """Build the full generation prompt from plans and optional feedback.

        The prompt instructs the downstream workspace agent to:
          1. Read the existing project structure and conventions
          2. Implement the automation plans by creating/modifying files
          3. Follow the repository's patterns for page objects, helpers, etc.
          4. Address any prior validation feedback

        Args:
            plans: Approved automation plans describing what to implement.
            validation_feedback: Optional feedback from prior failed validation attempts.

        Returns:
            Fully-rendered prompt string ready for the workspace agent SDK.
        """
        feedback = validation_feedback or []

        _log.info(
            "workspace_generation.building_prompt",
            extra={
                "plans_count": len(plans),
                "has_feedback": bool(feedback),
            },
        )

        system, user = self._prompt_template.render(
            plans=plans,
            validation_feedback=feedback,
        )
        # Combine system + user into a single prompt string since the Cursor SDK
        # takes a single prompt argument.
        return f"{system}\n\n{user}"
