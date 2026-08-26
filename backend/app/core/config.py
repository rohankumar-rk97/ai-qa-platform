from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from backend.app.core.constants import PROTECTED_BRANCHES, Environment
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Opts out of the JSON decoding pydantic-settings applies to collection fields so
# that `parse_csv` receives the raw comma-separated environment value.
CsvList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_name: str = "AI QA Engineering Platform"
    app_env: Environment = Environment.DEVELOPMENT
    log_level: str = "INFO"
    observability_mode: Literal["noop", "structured_log"] = "structured_log"
    api_auth_enabled: bool = True
    azure_tenant_id: str | None = None
    azure_client_id: str | None = None
    # Optional: containers/CI. Local development may use host az / DefaultAzureCredential.
    azure_devops_pat: SecretStr | None = None
    # Deprecated optional overrides; prefer config/catalog/qa-catalog.yaml.
    azure_devops_org: str | None = None
    azure_devops_project: str | None = None
    azure_repos_allowed_repositories: CsvList = Field(default_factory=list)
    azure_repos_target_branch: str = "main"
    azure_repos_allowed_target_branches: CsvList = Field(
        default_factory=lambda: sorted(PROTECTED_BRANCHES)
    )
    # Optional legacy Azure OpenAI fields (embeddings / fallback). Not required for boot.
    azure_openai_endpoint: str | None = None
    azure_openai_api_key: SecretStr | None = None
    azure_openai_deployment: str | None = None
    azure_openai_embedding_deployment: str | None = None
    # --- Universal LLM provider (preferred) ---
    # Model string follows litellm convention: "openai/gpt-4o",
    # "anthropic/claude-sonnet-4-20250514", "azure/<deployment>", "ollama/llama3", etc.
    # For Kiro gateway use "openai/<model>" with LLM_BASE_URL pointing at the gateway.
    llm_model: str | None = None
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_api_version: str | None = None
    llm_temperature: float = 0.0
    # --- Embedding provider (for knowledge retrieval) ---
    # Model string follows litellm convention: "azure/text-embedding-3-large",
    # "openai/text-embedding-3-small", "cohere/embed-english-v3.0", etc.
    # If unset, NullEmbeddingProvider is used (retrieval returns no results).
    embedding_model: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_base_url: str | None = None
    embedding_api_version: str | None = None
    embedding_dimension: int = Field(default=1536, ge=1, le=4096)
    # --- Vertex AI OpenAI-compatible endpoint (service account auth) ---
    vertex_ai_credentials_file: Path | None = None
    # --- Legacy Cursor SDK (deprecated, will be removed) ---
    cursor_api_key: SecretStr | None = None
    cursor_model: str = "auto"
    qa_catalog_path: Path = Path("config/catalog/qa-catalog.yaml")
    knowledge_root: Path = Path("config/knowledge")
    database_url: str = "postgresql+asyncpg://aiqa:aiqa@localhost:5432/aiqa"
    vector_db_url: str | None = None
    # Caps generate→review regeneration. Each retry is typically 1–3 minutes of LLM time;
    # after this budget the graph escalates to human approval rather than hard-blocking.
    max_workflow_retries: int = Field(default=2, ge=1, le=10)
    max_code_fix_attempts: int = Field(default=3, ge=1, le=10)
    max_command_seconds: int = Field(default=600, ge=1, le=3600)
    repository_workspace_root: Path = (
        Path.home() / ".cache" / "ai-qa-platform" / "workspaces"
    )
    local_repos_path: Path | None = None
    automation_profile_root: Path = Path("config/automation-profiles")
    worker_poll_seconds: float = Field(default=1.0, ge=0.1, le=60)
    worker_lease_seconds: int = Field(default=300, ge=30, le=3600)
    cors_origins: CsvList = Field(default_factory=lambda: ["http://localhost:5173"])
    requests_ca_bundle: Path | None = None
    # --- Playwright MCP (DOM inspection in Phase 2) ---
    playwright_mcp_enabled: bool = False
    playwright_mcp_command: str = "npx"
    playwright_mcp_args: CsvList = Field(
        default_factory=lambda: ["@playwright/mcp@latest"]
    )
    # --- GitHub (PR creation for GitHub-hosted repos) ---
    github_token: SecretStr | None = None
    github_api_url: str = "https://api.github.com"
    # --- Figma API (design context extraction) ---
    figma_access_token: SecretStr | None = None
    figma_max_files: int = Field(default=5, ge=1, le=20)
    figma_request_timeout: float = Field(default=30.0, ge=5.0, le=120.0)
    # --- Attachment parsing ---
    max_attachment_bytes: int = Field(default=10_000_000, ge=1_000, le=50_000_000)
    max_attachments: int = Field(default=10, ge=1, le=50)

    @field_validator(
        "azure_tenant_id",
        "azure_client_id",
        "azure_openai_endpoint",
        "azure_openai_api_key",
        "azure_openai_deployment",
        "azure_openai_embedding_deployment",
        "azure_devops_org",
        "azure_devops_project",
        "azure_devops_pat",
        "cursor_api_key",
        "figma_access_token",
        "github_token",
        "llm_model",
        "llm_api_key",
        "llm_base_url",
        "llm_api_version",
        "embedding_model",
        "embedding_api_key",
        "embedding_base_url",
        "embedding_api_version",
        "vector_db_url",
        "requests_ca_bundle",
        "vertex_ai_credentials_file",
        "local_repos_path",
        mode="before",
    )
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        """Treat a blank env var as unset so startup checks report it as missing."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "azure_repos_allowed_repositories",
        "azure_repos_allowed_target_branches",
        "cors_origins",
        mode="before",
    )
    @classmethod
    def parse_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @model_validator(mode="after")
    def secure_production(self) -> "Settings":
        target = self.azure_repos_target_branch.strip()
        allowed_targets = {
            branch.strip().casefold()
            for branch in self.azure_repos_allowed_target_branches
            if branch.strip()
        }
        if not target or target.casefold() not in allowed_targets:
            raise ValueError(
                "AZURE_REPOS_TARGET_BRANCH must be main/master or included in "
                "AZURE_REPOS_ALLOWED_TARGET_BRANCHES"
            )
        self.azure_repos_target_branch = target
        self.azure_repos_allowed_target_branches = sorted(allowed_targets)
        if self.app_env in {Environment.STAGING, Environment.PRODUCTION}:
            if not self.api_auth_enabled:
                raise ValueError("API authentication cannot be disabled outside development/test")
            if not self.azure_tenant_id or not self.azure_client_id:
                raise ValueError("Microsoft Entra settings are required outside development/test")
        return self

    @property
    def sync_database_url(self) -> str:
        return self.database_url.replace("+asyncpg", "")

    @property
    def checkpointer_database_url(self) -> str:
        return self.database_url.replace("+asyncpg", "")

    @property
    def effective_llm_model(self) -> str | None:
        """Resolve the active LLM model string (universal takes precedence over legacy)."""
        if self.llm_model:
            return self.llm_model
        # Legacy fallback: cursor_model is not a litellm model string, so we don't map it.
        return None

    @property
    def effective_llm_api_key(self) -> str | None:
        """Resolve the active LLM API key (universal takes precedence over legacy)."""
        if self.llm_api_key is not None:
            return self.llm_api_key.get_secret_value()
        if self.cursor_api_key is not None:
            return self.cursor_api_key.get_secret_value()
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
