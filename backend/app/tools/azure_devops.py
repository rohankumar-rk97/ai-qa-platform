import asyncio
import base64
import re
from datetime import datetime
from html import unescape
from typing import Any, Protocol
from urllib.parse import quote, urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.exceptions import ConfigurationError, IntegrationError
from backend.app.tools.work_item_git import LinkedGitArtifact, extract_linked_git_artifacts


class WorkItemComment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    text: str
    author: str | None = None
    created_at: datetime | None = None


class LinkedWorkItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int | None = None
    relation: str
    url: str


class AttachmentMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    url: str
    size_bytes: int | None = Field(default=None, ge=0)
    content_type: str | None = None


class WorkItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    revision: int
    work_item_type: str
    title: str
    state: str
    description: str
    description_html: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    assigned_to: str | None = None
    tags: list[str] = Field(default_factory=list)
    area_path: str | None = None
    iteration_path: str | None = None
    comments: list[WorkItemComment] = Field(default_factory=list)
    linked_items: list[LinkedWorkItem] = Field(default_factory=list)
    attachments: list[AttachmentMetadata] = Field(default_factory=list)
    linked_git: list[LinkedGitArtifact] = Field(default_factory=list)


class WorkItemProvider(Protocol):
    async def get_work_item(self, work_item_id: int | str) -> WorkItem: ...

    async def download_attachment(
        self, work_item_id: int | str, attachment_id: str, max_bytes: int = 10_000_000
    ) -> bytes: ...


class AzureDevOpsClient:
    def __init__(
        self,
        organization: str,
        project: str,
        secret: str,
        *,
        auth_mode: str = "pat",
        timeout_seconds: float = 20.0,
        max_attempts: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not organization or not project or not secret:
            raise ConfigurationError(
                "Azure DevOps organization, project, and credential are required"
            )
        if auth_mode == "bearer":
            authorization = f"Bearer {secret}"
        else:
            token = base64.b64encode(f":{secret}".encode()).decode()
            authorization = f"Basic {token}"
        self.organization_url = f"https://dev.azure.com/{quote(organization.strip('/'), safe='')}"
        self.project = project.strip("/")
        self.project_url = f"{self.organization_url}/{quote(self.project, safe='')}"
        self.client = httpx.AsyncClient(
            headers={"Authorization": authorization, "Accept": "application/json"},
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
        )
        self.max_attempts = max_attempts

    async def close(self) -> None:
        await self.client.aclose()

    def _base_url(self, scope: str) -> str:
        """Work items are addressed org-wide; most other APIs are project-scoped."""
        if scope == "organization":
            return self.organization_url
        if scope == "project":
            return self.project_url
        raise ValueError("scope must be 'project' or 'organization'")

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | list[dict[str, Any]] | None = None,
        scope: str = "project",
        base_url: str | None = None,
    ) -> Any:
        if not path.startswith("/") or "://" in path:
            raise ValueError("Azure DevOps path must be relative to the configured project")
        root = base_url or self._base_url(scope)
        response: httpx.Response | None = None
        for attempt in range(self.max_attempts):
            try:
                response = await self.client.request(method, f"{root}{path}", json=json)
                if response.status_code not in {429, 502, 503, 504}:
                    break
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt + 1 == self.max_attempts:
                    raise IntegrationError("Azure DevOps request failed") from exc
            if attempt + 1 < self.max_attempts:
                await asyncio.sleep(0.25 * (2**attempt))
        if response is None:
            raise IntegrationError("Azure DevOps returned no response")
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise IntegrationError(
                f"Azure DevOps returned HTTP {response.status_code}",
                status_code=response.status_code,
            ) from exc
        return response.json()

    async def get_commit_changes(
        self,
        repository_id: str,
        commit_id: str,
        *,
        top: int = 200,
    ) -> dict[str, Any]:
        """Fetch the list of changed items for a single commit.

        Uses: GET /_apis/git/repositories/{repo}/commits/{sha}/changes
        Returns the raw ADO response dict with a ``changes`` list.
        """
        path = (
            f"/_apis/git/repositories/{quote(repository_id, safe='')}"
            f"/commits/{quote(commit_id, safe='')}/changes"
            f"?top={top}&api-version=7.1"
        )
        result = await self.request("GET", path)
        if not isinstance(result, dict):
            raise IntegrationError("Invalid commit changes response from Azure DevOps")
        return result

    async def get_commit(
        self,
        repository_id: str,
        commit_id: str,
    ) -> dict[str, Any]:
        """Fetch metadata for a single commit (message, author, date).

        Uses: GET /_apis/git/repositories/{repo}/commits/{sha}
        """
        path = (
            f"/_apis/git/repositories/{quote(repository_id, safe='')}"
            f"/commits/{quote(commit_id, safe='')}"
            f"?api-version=7.1"
        )
        result = await self.request("GET", path)
        if not isinstance(result, dict):
            raise IntegrationError("Invalid commit response from Azure DevOps")
        return result

    async def get_pull_request_commits(
        self,
        repository_id: str,
        pull_request_id: str,
        *,
        top: int = 50,
    ) -> list[dict[str, Any]]:
        """List commits in a pull request.

        Uses: GET /_apis/git/repositories/{repo}/pullRequests/{prId}/commits
        """
        path = (
            f"/_apis/git/repositories/{quote(repository_id, safe='')}"
            f"/pullRequests/{quote(pull_request_id, safe='')}/commits"
            f"?$top={top}&api-version=7.1"
        )
        result = await self.request("GET", path)
        if not isinstance(result, dict) or not isinstance(result.get("value"), list):
            raise IntegrationError("Invalid PR commits response from Azure DevOps")
        return list(result["value"])

    async def get_diff_between_commits(
        self,
        repository_id: str,
        base_commit: str,
        target_commit: str,
        *,
        top: int = 200,
    ) -> dict[str, Any]:
        """Get the diff (changed items) between two commits.

        Uses: GET /_apis/git/repositories/{repo}/diffs/commits
        """
        path = (
            f"/_apis/git/repositories/{quote(repository_id, safe='')}"
            f"/diffs/commits"
            f"?baseVersion={quote(base_commit, safe='')}"
            f"&baseVersionType=commit"
            f"&targetVersion={quote(target_commit, safe='')}"
            f"&targetVersionType=commit"
            f"&$top={top}&api-version=7.1"
        )
        result = await self.request("GET", path)
        if not isinstance(result, dict):
            raise IntegrationError("Invalid diff response from Azure DevOps")
        return result

    async def download(self, path: str, *, max_bytes: int, scope: str = "project") -> bytes:
        if not path.startswith("/") or "://" in path:
            raise ValueError("Azure DevOps path must be relative to the configured project")
        if not 1 <= max_bytes <= 25_000_000:
            raise ValueError("Invalid attachment size limit")
        try:
            async with self.client.stream("GET", f"{self._base_url(scope)}{path}") as response:
                response.raise_for_status()
                declared = response.headers.get("content-length")
                if declared is not None and int(declared) > max_bytes:
                    raise IntegrationError("Attachment exceeds configured size limit")
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > max_bytes:
                        raise IntegrationError("Attachment exceeds configured size limit")
                return bytes(content)
        except (httpx.HTTPError, ValueError) as exc:
            raise IntegrationError("Azure DevOps attachment download failed") from exc


class AzureDevOpsWorkItemProvider:
    def __init__(self, client: AzureDevOpsClient) -> None:
        self.client = client

    async def get_work_item(self, work_item_id: int | str) -> WorkItem:
        item_id = self._item_id(work_item_id)
        # Work item ids are unique across the organization, and an id often belongs to a
        # project other than the configured one, so read it at organization scope.
        result = await self.client.request(
            "GET",
            f"/_apis/wit/workitems/{item_id}?$expand=relations&api-version=7.1",
            scope="organization",
        )
        if not isinstance(result, dict):
            raise IntegrationError("Azure DevOps returned an invalid work item")
        fields = result.get("fields")
        if not isinstance(fields, dict):
            raise IntegrationError("Azure DevOps work item fields are invalid")
        comments_result = await self._comments_payload(item_id, fields)
        relations = result.get("relations", [])
        if not isinstance(relations, list):
            relations = []
        return WorkItem(
            id=item_id,
            revision=int(result.get("rev", 0)),
            work_item_type=str(fields.get("System.WorkItemType", "")),
            title=str(fields.get("System.Title", "")),
            state=str(fields.get("System.State", "")),
            description=self._plain_text(fields.get("System.Description")),
            description_html=str(fields.get("System.Description") or ""),
            acceptance_criteria=self._acceptance_criteria(
                fields.get("Microsoft.VSTS.Common.AcceptanceCriteria")
            ),
            assigned_to=self._identity(fields.get("System.AssignedTo")),
            tags=[
                tag.strip()
                for tag in str(fields.get("System.Tags", "")).split(";")
                if tag.strip()
            ],
            area_path=self._optional_string(fields.get("System.AreaPath")),
            iteration_path=self._optional_string(fields.get("System.IterationPath")),
            comments=self._comments(comments_result),
            linked_items=self._links(relations),
            attachments=self._attachments(relations),
            linked_git=extract_linked_git_artifacts(relations),
        )

    async def _comments_payload(self, item_id: int, fields: dict[str, Any]) -> Any:
        """Comments are only served project-scoped, so use the item's owning project."""
        owning_project = str(fields.get("System.TeamProject", "") or "").strip()
        base_url = (
            f"{self.client.organization_url}/{quote(owning_project, safe='')}"
            if owning_project
            else None
        )
        try:
            return await self.client.request(
                "GET",
                f"/_apis/wit/workitems/{item_id}/comments?api-version=7.1-preview.4",
                base_url=base_url,
            )
        except IntegrationError:
            return {}

    async def download_attachment(
        self, work_item_id: int | str, attachment_id: str, max_bytes: int = 10_000_000
    ) -> bytes:
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", attachment_id):
            raise ValueError("Invalid attachment id")
        work_item = await self.get_work_item(work_item_id)
        if attachment_id.casefold() not in {
            attachment.id.casefold() for attachment in work_item.attachments
        }:
            raise ValueError("Attachment does not belong to the requested work item")
        return await self.client.download(
            f"/_apis/wit/attachments/{attachment_id}?api-version=7.1",
            max_bytes=max_bytes,
            scope="organization",
        )

    @staticmethod
    def _item_id(value: int | str) -> int:
        if isinstance(value, bool) or not str(value).isdigit() or int(value) <= 0:
            raise ValueError("work_item_id must be a positive integer")
        return int(value)

    @staticmethod
    def _plain_text(value: object) -> str:
        text = "" if value is None else str(value)
        return unescape(re.sub(r"<[^>]+>", "\n", text)).strip()

    @classmethod
    def _acceptance_criteria(cls, value: object) -> list[str]:
        return [
            line.strip(" \t\r\n-*")
            for line in cls._plain_text(value).splitlines()
            if line.strip(" \t\r\n-*")
        ]

    @staticmethod
    def _identity(value: object) -> str | None:
        if isinstance(value, dict):
            display_name = value.get("displayName")
            return str(display_name) if display_name else None
        return str(value) if value else None

    @staticmethod
    def _optional_string(value: object) -> str | None:
        return str(value) if value is not None else None

    @staticmethod
    def _comments(value: object) -> list[WorkItemComment]:
        if not isinstance(value, dict) or not isinstance(value.get("comments"), list):
            return []
        comments: list[WorkItemComment] = []
        for raw in value["comments"]:
            if not isinstance(raw, dict):
                continue
            author = raw.get("createdBy")
            comments.append(
                WorkItemComment(
                    id=int(raw.get("id", 0)),
                    text=str(raw.get("text", "")),
                    author=(
                        str(author.get("displayName"))
                        if isinstance(author, dict) and author.get("displayName")
                        else None
                    ),
                    created_at=raw.get("createdDate"),
                )
            )
        return comments

    @staticmethod
    def _links(relations: list[object]) -> list[LinkedWorkItem]:
        links: list[LinkedWorkItem] = []
        for relation in relations:
            if not isinstance(relation, dict) or relation.get("rel") == "AttachedFile":
                continue
            url = str(relation.get("url", ""))
            name = urlparse(url).path.rsplit("/", 1)[-1]
            links.append(
                LinkedWorkItem(
                    id=int(name) if name.isdigit() else None,
                    relation=str(relation.get("rel", "")),
                    url=url,
                )
            )
        return links

    @staticmethod
    def _attachments(relations: list[object]) -> list[AttachmentMetadata]:
        attachments: list[AttachmentMetadata] = []
        for relation in relations:
            if not isinstance(relation, dict) or relation.get("rel") != "AttachedFile":
                continue
            url = str(relation.get("url", ""))
            attributes = relation.get("attributes")
            metadata = attributes if isinstance(attributes, dict) else {}
            attachment_id = urlparse(url).path.rsplit("/", 1)[-1]
            attachments.append(
                AttachmentMetadata(
                    id=attachment_id,
                    name=str(metadata.get("name", attachment_id)),
                    url=url,
                    size_bytes=metadata.get("resourceSize"),
                    content_type=metadata.get("resourceType"),
                )
            )
        return attachments
