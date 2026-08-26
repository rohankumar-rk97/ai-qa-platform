"""Typed QA catalog: org/project, platforms, repos, and component routing."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Platform(CatalogModel):
    id: str
    label: str = ""
    host: str = ""
    framework_platform: str = ""
    default_env: str = "prod"
    shares_app_code_with: str | None = None


class Component(CatalogModel):
    """One mapped development repository."""

    dev_repo: str
    product: str
    surface: Literal["ui", "api"]
    test_repo: str
    platforms: list[str] = Field(default_factory=list)
    knowledge_pack: str | None = None
    github_connection_id: str | None = None
    azure_repository: str | None = None
    local_dir: str | None = None
    dev_local_dir: str | None = None
    app: str | None = None
    domain: str | None = None
    protocols: list[str] = Field(default_factory=list)
    rp_project: str | None = None

    @property
    def pack_key(self) -> str:
        return self.knowledge_pack or self.product

    @property
    def clone_name(self) -> str:
        """Repository identifier used for clone/PR allowlisting."""
        if self.azure_repository:
            return self.azure_repository
        return self.test_repo


class QaRepos(CatalogModel):
    api: str
    ui: str


class Catalog(CatalogModel):
    """Versioned org/repo map. Secrets never live here."""

    azure_org: str
    azure_project: str
    qa_repos: QaRepos
    platforms: list[Platform] = Field(default_factory=list)
    repositories: list[str] = Field(default_factory=list)
    components: list[Component] = Field(default_factory=list)
    target_branch: str = "main"
    allowed_target_branches: list[str] = Field(default_factory=lambda: ["main", "master"])

    @field_validator("azure_org", mode="before")
    @classmethod
    def normalize_org(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        text = value.strip().rstrip("/")
        prefix = "https://dev.azure.com/"
        if text.lower().startswith(prefix):
            return text[len(prefix) :].split("/")[0]
        return text

    @model_validator(mode="after")
    def derive_repositories(self) -> Catalog:
        names = {item.strip() for item in self.repositories if item.strip()}
        names.add(self.qa_repos.api.strip())
        names.add(self.qa_repos.ui.strip())
        for component in self.components:
            if not component.dev_repo or component.dev_repo.startswith("REPLACE_WITH_"):
                continue
            names.add(component.dev_repo.strip())
            names.add(component.test_repo.strip())
            names.add(component.clone_name.strip())
        self.repositories = sorted(names)
        return self

    def organization(self) -> str:
        return self.azure_org

    def project(self) -> str:
        return self.azure_project

    def allowed_repositories(self) -> list[str]:
        return list(self.repositories)

    def component_for_repository(self, repository: str) -> Component | None:
        key = repository.casefold()
        for component in self.components:
            candidates = {
                component.dev_repo.casefold(),
                component.test_repo.casefold(),
                component.clone_name.casefold(),
            }
            if component.azure_repository:
                candidates.add(component.azure_repository.casefold())
            if key in candidates:
                return component
        return None

    def component_for_connection(self, connection_id: str) -> Component | None:
        """Map an Azure→GitHub connection GUID to a catalog component."""
        key = connection_id.strip().casefold()
        if not key or key.startswith("replace_with_"):
            return None
        for component in self.components:
            guid = (component.github_connection_id or "").strip()
            if not guid or guid.casefold().startswith("replace_with_"):
                continue
            if guid.casefold() == key:
                return component
        return None

    def platform_ids(self) -> set[str]:
        return {platform.id for platform in self.platforms}
