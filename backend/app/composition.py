from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.agents.automation import (
    AutomationGenerationAgent,
    AutomationPlanningAgent,
    CodeValidationAgent,
)
from backend.app.agents.qa import (
    AutomationSurfaceAgent,
    IndependentReviewAgent,
    RequirementAgent,
    TestCaseAgent,
    TestScenarioAgent,
)
from backend.app.agents.regression_selection import RegressionSelectionAgent
from backend.app.agents.requirement_validation import RequirementValidationAgent
from backend.app.agents.workspace_generation import WorkspaceGenerationAgent
from backend.app.catalog import load_catalog
from backend.app.core.config import Settings
from backend.app.core.exceptions import ConfigurationError
from backend.app.llm.provider import LLMProvider
from backend.app.llm.universal import UniversalLLMProvider
from backend.app.llm.vertex_auth import VertexAITokenProvider
from backend.app.llm.workspace_agent import CursorWorkspaceAgent
from backend.app.prompts.loader import PromptLoader
from backend.app.retrieval.contracts import Embedder
from backend.app.retrieval.embedding import LiteLLMEmbeddingProvider, NullEmbeddingProvider
from backend.app.retrieval.knowledge_indexer import KnowledgeIndexingPipeline
from backend.app.retrieval.pgvector_store import PgVectorStore
from backend.app.retrieval.search import KnowledgeSearchService
from backend.app.services.attachment_context import AttachmentContextService
from backend.app.services.document_parser import DocumentParserService
from backend.app.services.live import LiveWorkflowServices
from backend.app.tools.ado_auth import resolve_ado_credential
from backend.app.tools.azure_devops import AzureDevOpsClient, AzureDevOpsWorkItemProvider
from backend.app.tools.azure_repos import AzureReposPullRequestProvider
from backend.app.tools.execution import (
    AllowlistedExecutor,
    CommandValidator,
    ProfiledExecutionService,
)
from backend.app.tools.figma import FigmaClient
from backend.app.tools.git import GitProvider
from backend.app.tools.github import GitHubPullRequestProvider
from backend.app.tools.playwright_mcp import PlaywrightMCPTool
from backend.app.workflows.qa import QAAgents

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WorkflowComponents:
    agents: QAAgents
    services: LiveWorkflowServices
    azure_client: AzureDevOpsClient
    knowledge_search: KnowledgeSearchService
    knowledge_indexer: KnowledgeIndexingPipeline
    attachment_context_service: AttachmentContextService | None = None
    regression_selection_agent: RegressionSelectionAgent | None = None
    playwright_mcp: PlaywrightMCPTool | None = None


class NullEmbedder:
    """Placeholder embedder for the legacy VectorStore interface."""

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[] for _ in texts]

    async def embed_query(self, text: str) -> list[float]:
        del text
        return []


def _build_embedding_provider(
    settings: Settings,
) -> LiteLLMEmbeddingProvider | NullEmbeddingProvider:
    """Build the embedding provider from settings.

    Returns LiteLLMEmbeddingProvider when EMBEDDING_MODEL is configured,
    otherwise returns NullEmbeddingProvider (retrieval returns no results
    but the system boots and runs without errors).
    """
    if not settings.embedding_model:
        _log.info(
            "Embedding provider not configured (EMBEDDING_MODEL unset). "
            "Knowledge retrieval will return empty results."
        )
        return NullEmbeddingProvider(dimension=settings.embedding_dimension)

    api_key = (
        settings.embedding_api_key.get_secret_value()
        if settings.embedding_api_key
        else None
    )
    return LiteLLMEmbeddingProvider(
        model=settings.embedding_model,
        api_key=api_key,
        base_url=settings.embedding_base_url,
        api_version=settings.embedding_api_version,
        dimension=settings.embedding_dimension,
    )


def _build_llm_provider(settings: Settings) -> LLMProvider:
    """Build the LLM provider from settings.

    Priority:
      1. Universal provider (LLM_MODEL is set) — routes via litellm to any backend.
      2. Legacy Cursor SDK (CURSOR_API_KEY is set, LLM_MODEL is not) — deprecated path.

    To switch models, change LLM_MODEL and LLM_API_KEY in the environment. No code
    changes required.
    """
    if settings.llm_model:
        # Universal path — preferred.
        api_key = (
            settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
        )
        base_url = settings.llm_base_url

        # Vertex AI OpenAI-compatible endpoint: dynamically obtain token and base URL
        # from service account credentials (mirrors Go implementation pattern).
        if settings.vertex_ai_credentials_file:
            vertex_provider = VertexAITokenProvider(
                credentials_file=settings.vertex_ai_credentials_file,
            )
            base_url = vertex_provider.get_base_url()

        return UniversalLLMProvider(
            model=settings.llm_model,
            api_key=api_key,
            api_key_provider=(
                vertex_provider.get_token
                if settings.vertex_ai_credentials_file
                else None
            ),
            base_url=base_url,
            api_version=settings.llm_api_version,
            temperature=settings.llm_temperature,
            max_retries=settings.max_workflow_retries,
            timeout=settings.max_command_seconds,
        )

    # Legacy fallback: Cursor SDK.
    if settings.cursor_api_key and settings.cursor_api_key.get_secret_value().strip():
        _log.warning(
            "Using deprecated CursorStructuredProvider. Set LLM_MODEL to migrate "
            "to the universal provider (e.g. LLM_MODEL=openai/gpt-4o)."
        )
        from backend.app.llm.cursor import CursorStructuredProvider

        return CursorStructuredProvider(
            api_key=settings.cursor_api_key.get_secret_value(),
            model=settings.cursor_model,
            cwd=Path.cwd(),
        )

    raise ConfigurationError(
        "No LLM provider configured. Set LLM_MODEL + LLM_API_KEY, "
        "or the legacy CURSOR_API_KEY."
    )


def _required_live_settings(settings: Settings) -> None:
    missing: list[str] = []
    # Accept either universal or legacy cursor config.
    has_llm = bool(settings.llm_model)
    has_cursor = (
        settings.cursor_api_key is not None
        and bool(settings.cursor_api_key.get_secret_value().strip())
    )
    if not has_llm and not has_cursor:
        missing.append("LLM_MODEL (or legacy CURSOR_API_KEY)")
    if not settings.automation_profile_root.resolve().is_dir():
        raise ConfigurationError(
            f"Automation profile directory does not exist: {settings.automation_profile_root}"
        )
    if missing:
        raise ConfigurationError("Workflow live configuration is incomplete: " + ", ".join(missing))
    # Catalog + ADO credential are validated eagerly so failures are actionable.
    load_catalog(settings.qa_catalog_path)
    resolve_ado_credential(settings)


def build_automation_surface_agent(settings: Settings) -> AutomationSurfaceAgent | None:
    """Agent used at workflow-creation time to break API/UI repository ties.

    Returns ``None`` when no LLM provider is configured so repository resolution
    degrades to the API-first default rather than failing the request.
    """
    try:
        provider = _build_llm_provider(settings)
    except ConfigurationError:
        return None
    return AutomationSurfaceAgent(provider, PromptLoader())


def _build_workspace_generation_agent(
    settings: Settings, prompts: PromptLoader
) -> tuple[WorkspaceGenerationAgent | None, CursorWorkspaceAgent | None]:
    """Build the workspace generation agent and its workspace agent when available.

    The workspace agent runs a Cursor agent with full tools inside the cloned repo,
    enabling it to read, create, and modify files directly rather than producing
    unified diffs blindly. Falls back to (None, None) when CURSOR_API_KEY is not
    configured.

    Returns:
        Tuple of (WorkspaceGenerationAgent, CursorWorkspaceAgent) or (None, None)
        if Cursor SDK is unavailable.
    """
    cursor_key = (
        settings.cursor_api_key.get_secret_value()
        if settings.cursor_api_key
        else None
    )
    if not cursor_key or not cursor_key.strip():
        _log.info(
            "Workspace generation agent unavailable — CURSOR_API_KEY not set. "
            "Falling back to LLM diff-based generation."
        )
        return None, None

    try:
        workspace_agent = CursorWorkspaceAgent(
            api_key=cursor_key,
            model=settings.cursor_model,
            use_project_settings=True,
            timeout_seconds=float(settings.max_command_seconds),
        )
    except ValueError as exc:
        _log.warning("Failed to build workspace agent: %s", exc)
        return None, None

    return WorkspaceGenerationAgent(prompts, prompt_version="v2"), workspace_agent


def _build_pull_request_provider(
    settings: Settings,
    azure_client: AzureDevOpsClient,
    allowed_repositories: list[str],
    allowed_branches: frozenset[str],
) -> AzureReposPullRequestProvider | GitHubPullRequestProvider:
    """Select PR provider: GitHub when GITHUB_TOKEN is set, Azure DevOps otherwise."""
    if settings.github_token is not None:
        token = settings.github_token.get_secret_value().strip()
        if token:
            return GitHubPullRequestProvider(
                token=token,
                allowed_repositories=allowed_repositories,
                allowed_target_branches=allowed_branches,
                base_url=settings.github_api_url,
            )
    return AzureReposPullRequestProvider(
        azure_client,
        allowed_repositories,
        allowed_target_branches=allowed_branches,
    )


def build_workflow_components(
    settings: Settings, sessions: async_sessionmaker[AsyncSession]
) -> WorkflowComponents:
    """Composition root. It is intentionally called lazily when a job is dispatched."""
    _required_live_settings(settings)

    catalog = load_catalog(settings.qa_catalog_path)
    organization = settings.azure_devops_org or catalog.organization()
    project = settings.azure_devops_project or catalog.project()
    allowed_repositories = (
        list(settings.azure_repos_allowed_repositories)
        if settings.azure_repos_allowed_repositories
        else catalog.allowed_repositories()
    )
    target_branch = settings.azure_repos_target_branch or catalog.target_branch
    allowed_branches = (
        frozenset(settings.azure_repos_allowed_target_branches)
        if settings.azure_repos_allowed_target_branches
        else frozenset(catalog.allowed_target_branches)
    )

    credential = resolve_ado_credential(settings)
    provider = _build_llm_provider(settings)
    prompts = PromptLoader()
    workspace_gen_agent, cursor_workspace_agent = _build_workspace_generation_agent(
        settings, prompts
    )
    agents = QAAgents(
        requirement=RequirementAgent(provider, prompts, prompt_version="v2"),
        scenarios=TestScenarioAgent(provider, prompts),
        test_cases=TestCaseAgent(provider, prompts),
        review=IndependentReviewAgent(provider, prompts),
        planning=AutomationPlanningAgent(provider, prompts),
        generation=AutomationGenerationAgent(provider, prompts),
        code_review=CodeValidationAgent(provider, prompts),
        requirement_validation=RequirementValidationAgent(provider, prompts),
        workspace_generation=workspace_gen_agent,
    )
    azure_client = AzureDevOpsClient(
        organization,
        project,
        credential.secret,
        auth_mode=credential.mode,
    )
    settings.repository_workspace_root.mkdir(parents=True, exist_ok=True)
    executor = AllowlistedExecutor(
        settings.repository_workspace_root,
        timeout_seconds=settings.max_command_seconds,
    )
    validator = CommandValidator(settings.automation_profile_root)
    embedder: Embedder = NullEmbedder()

    # --- Knowledge retrieval layer ---
    embedding_provider = _build_embedding_provider(settings)
    vector_store = PgVectorStore(sessions)
    knowledge_search = KnowledgeSearchService(
        embedder=embedding_provider,
        store=vector_store,  # type: ignore[arg-type]  # PgVectorStore satisfies KnowledgeStore at runtime
    )
    knowledge_indexer = KnowledgeIndexingPipeline(
        embedder=embedding_provider,
        store=vector_store,  # type: ignore[arg-type]  # PgVectorStore satisfies KnowledgeStore at runtime
    )
    enable_vector_retrieval = settings.embedding_model is not None

    def knowledge_product_for_repository(repository: str) -> str | None:
        component = catalog.component_for_repository(repository)
        return component.pack_key if component else None

    # --- Playwright MCP tool (optional, for DOM inspection in Phase 2) ---
    playwright_mcp: PlaywrightMCPTool | None = None
    if settings.playwright_mcp_enabled:
        playwright_mcp = PlaywrightMCPTool(
            command=settings.playwright_mcp_command,
            args=tuple(settings.playwright_mcp_args),
        )
        _log.info("Playwright MCP tool configured for DOM inspection")

    # --- Attachment Context Service (PDF/Word/Figma extraction) ---
    figma_client: FigmaClient | None = None
    if settings.figma_access_token:
        figma_token = (
            settings.figma_access_token.get_secret_value()
            if hasattr(settings.figma_access_token, "get_secret_value")
            else str(settings.figma_access_token)
        )
        if figma_token.strip():
            figma_client = FigmaClient(
                figma_token,
                timeout_seconds=settings.figma_request_timeout,
                max_depth=10,
                max_attempts=3,
            )
            _log.info("Figma API client configured for design extraction")

    work_item_provider = AzureDevOpsWorkItemProvider(azure_client)
    document_parser = DocumentParserService(
        max_bytes=settings.max_attachment_bytes,
    )
    attachment_context_service = AttachmentContextService(
        work_items=work_item_provider,
        document_parser=document_parser,
        figma_client=figma_client,
        max_attachments=settings.max_attachments,
        max_attachment_bytes=settings.max_attachment_bytes,
        max_figma_files=settings.figma_max_files,
    )

    services = LiveWorkflowServices(
        work_items=work_item_provider,
        vectors=vector_store,
        embedder=embedder,
        git=GitProvider(executor, allowed_repositories, local_repos_path=settings.local_repos_path),
        executor=ProfiledExecutionService(validator, executor),
        command_validator=validator,
        pull_requests=_build_pull_request_provider(
            settings, azure_client, allowed_repositories, allowed_branches
        ),
        pull_request_target_branch=target_branch,
        knowledge_root=settings.knowledge_root,
        knowledge_product_for_repository=knowledge_product_for_repository,
        enable_vector_retrieval=enable_vector_retrieval,
        workspace_agent=cursor_workspace_agent,
        playwright_mcp=playwright_mcp,
        attachment_context_service=attachment_context_service,
        knowledge_search=knowledge_search,
        knowledge_indexer=knowledge_indexer,
    )

    # --- Regression Selection Agent ---
    regression_agent = RegressionSelectionAgent(provider, prompts)

    return WorkflowComponents(
        agents=agents,
        services=services,
        azure_client=azure_client,
        knowledge_search=knowledge_search,
        knowledge_indexer=knowledge_indexer,
        attachment_context_service=attachment_context_service,
        regression_selection_agent=regression_agent,
        playwright_mcp=playwright_mcp,
    )
