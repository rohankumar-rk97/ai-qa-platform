"""Figma REST API client for extracting design context.

Fetches file trees, components, text content, and comments from Figma files
using the Figma REST API v1. Used by the attachment context service to enrich
requirement analysis with design specifications.

This is a Tool-layer module: it handles external I/O only, no business logic.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Final
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from backend.app.core.exceptions import ConfigurationError, IntegrationError
from backend.app.models.attachment import (
    FigmaComment,
    FigmaComponent,
    FigmaDesignContext,
    FigmaFrame,
)

_log = logging.getLogger(__name__)

_FIGMA_API_BASE: Final[str] = "https://api.figma.com"

# URL patterns for Figma file links.
# Matches: /file/{key}/..., /design/{key}/..., /proto/{key}/...
_FIGMA_URL_RE = re.compile(
    r"https?://(?:www\.)?figma\.com/(?:file|design|proto)/(?P<key>[a-zA-Z0-9]+)",
    re.IGNORECASE,
)

# Node ID in query string uses format like "123-456" or "123:456"
_NODE_ID_SEPARATORS = re.compile(r"[-:]")


def parse_figma_url(url: str) -> tuple[str, str | None] | None:
    """Extract file key and optional node ID from a Figma URL.

    Args:
        url: A Figma file/design/proto URL.

    Returns:
        Tuple of (file_key, node_id_or_None), or None if not a valid Figma URL.
    """
    match = _FIGMA_URL_RE.search(url)
    if not match:
        return None

    file_key = match.group("key")

    # Extract node-id from query params
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    node_id_raw = params.get("node-id", params.get("node_id", [None]))[0]

    node_id: str | None = None
    if node_id_raw:
        # Figma node IDs use "X:Y" in API but "X-Y" in URLs — normalize to "X:Y"
        decoded = unquote(node_id_raw)
        node_id = _NODE_ID_SEPARATORS.sub(":", decoded)

    return file_key, node_id


class FigmaClient:
    """Async client for the Figma REST API v1.

    Fetches file structures, node trees, and comments to extract design
    context for test generation. Follows the same retry/timeout pattern
    as AzureDevOpsClient.

    Args:
        access_token: Figma personal access token or OAuth token.
        timeout_seconds: HTTP request timeout.
        max_attempts: Maximum retry attempts for transient failures.
        max_depth: Maximum depth for recursive node tree traversal.
        transport: Optional httpx transport for testing.
    """

    def __init__(
        self,
        access_token: str,
        *,
        timeout_seconds: float = 30.0,
        max_attempts: int = 3,
        max_depth: int = 10,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not access_token or not access_token.strip():
            raise ConfigurationError("Figma access token is required")
        self._max_attempts = max_attempts
        self._max_depth = max_depth
        self._client = httpx.AsyncClient(
            base_url=_FIGMA_API_BASE,
            headers={
                "X-Figma-Token": access_token.strip(),
                "Accept": "application/json",
            },
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def __aenter__(self) -> FigmaClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    # ──────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────

    async def get_file(self, file_key: str) -> dict[str, Any]:
        """Fetch the full file document tree.

        Uses: GET /v1/files/{file_key}?depth={max_depth}
        """
        return await self._request(
            "GET", f"/v1/files/{file_key}", params={"depth": str(self._max_depth)}
        )

    async def get_file_nodes(self, file_key: str, node_ids: list[str]) -> dict[str, Any]:
        """Fetch specific nodes from a file.

        Uses: GET /v1/files/{file_key}/nodes?ids={comma-separated}
        """
        if not node_ids:
            raise ValueError("node_ids must not be empty")
        ids_param = ",".join(node_ids)
        return await self._request(
            "GET", f"/v1/files/{file_key}/nodes", params={"ids": ids_param}
        )

    async def get_comments(self, file_key: str) -> list[dict[str, Any]]:
        """Fetch all comments on a Figma file.

        Uses: GET /v1/files/{file_key}/comments
        """
        result = await self._request("GET", f"/v1/files/{file_key}/comments")
        comments = result.get("comments", [])
        if not isinstance(comments, list):
            return []
        return comments

    async def get_design_context(self, url: str) -> FigmaDesignContext:
        """Extract full design context from a Figma URL.

        This is the primary method used by the attachment context service.
        It parses the URL, fetches the file/node tree, extracts frames,
        components, text content, and comments into a structured model.

        Args:
            url: A Figma file/design URL.

        Returns:
            FigmaDesignContext with all extracted design data.

        Raises:
            IntegrationError: When the URL is invalid or API calls fail.
        """
        parsed = parse_figma_url(url)
        if parsed is None:
            raise IntegrationError(f"Invalid Figma URL: {url}")

        file_key, node_id = parsed

        # Fetch file structure (or specific node subtree)
        if node_id:
            file_data = await self.get_file_nodes(file_key, [node_id])
            # Nodes response wraps each node under "nodes" → {id} → "document"
            nodes_map = file_data.get("nodes", {})
            if node_id in nodes_map:
                document = nodes_map[node_id].get("document", {})
            else:
                # Fallback: fetch full file
                full_file = await self.get_file(file_key)
                document = full_file.get("document", {})
        else:
            file_data = await self.get_file(file_key)
            document = file_data.get("document", {})

        file_name = file_data.get("name", "") or document.get("name", f"Figma file {file_key}")

        # Extract structured data from document tree
        frames = self._extract_frames(document)
        components = self._extract_components(file_data)
        text_content = self._extract_all_text(document)

        # Fetch comments
        comments = await self._fetch_comments(file_key)

        # Build annotations from unresolved comments
        annotations = [c.message for c in comments if not c.resolved and c.message.strip()]

        return FigmaDesignContext(
            file_name=file_name,
            file_key=file_key,
            url=url,
            frames=frames,
            components=components,
            text_content=text_content,
            comments=comments,
            annotations=annotations,
        )

    # ──────────────────────────────────────────────────────────────────────
    # HTTP request with retry
    # ──────────────────────────────────────────────────────────────────────

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Make an HTTP request to the Figma API with retries."""
        response: httpx.Response | None = None
        for attempt in range(self._max_attempts):
            try:
                response = await self._client.request(method, path, params=params)
                if response.status_code not in {429, 502, 503, 504}:
                    break
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt + 1 == self._max_attempts:
                    raise IntegrationError("Figma API request failed") from exc
            if attempt + 1 < self._max_attempts:
                await asyncio.sleep(0.5 * (2**attempt))

        if response is None:
            raise IntegrationError("Figma API returned no response")

        if response.status_code == 403:
            raise IntegrationError(
                "Figma access token is invalid or expired", status_code=403
            )
        if response.status_code == 404:
            raise IntegrationError(
                "Figma file not found (may be deleted or inaccessible)", status_code=404
            )

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise IntegrationError(
                f"Figma API returned HTTP {response.status_code}",
                status_code=response.status_code,
            ) from exc

        result = response.json()
        if not isinstance(result, dict):
            raise IntegrationError("Figma API returned invalid response")
        return result

    # ──────────────────────────────────────────────────────────────────────
    # Tree extraction helpers
    # ──────────────────────────────────────────────────────────────────────

    def _extract_frames(self, document: dict[str, Any]) -> list[FigmaFrame]:
        """Extract top-level frames (screens/artboards) from the document tree."""
        frames: list[FigmaFrame] = []
        children = document.get("children", [])
        if not isinstance(children, list):
            return frames

        for child in children:
            if not isinstance(child, dict):
                continue
            node_type = child.get("type", "")
            # Pages contain frames; frames are the actual screens
            if node_type == "CANVAS":
                # This is a page — look for frames within it
                page_children = child.get("children", [])
                if isinstance(page_children, list):
                    for frame_node in page_children:
                        if isinstance(frame_node, dict) and frame_node.get("type") == "FRAME":
                            frames.append(self._build_frame(frame_node))
            elif node_type == "FRAME":
                frames.append(self._build_frame(child))

        return frames

    def _build_frame(self, node: dict[str, Any]) -> FigmaFrame:
        """Build a FigmaFrame from a FRAME node."""
        children_names: list[str] = []
        text_layers: list[str] = []

        frame_children = node.get("children", [])
        if isinstance(frame_children, list):
            for child in frame_children:
                if not isinstance(child, dict):
                    continue
                name = child.get("name", "")
                if name:
                    children_names.append(name)
            # Recursively extract text from within this frame
            text_layers = self._extract_text_from_node(node)

        return FigmaFrame(
            name=node.get("name", ""),
            id=node.get("id", ""),
            children_names=children_names,
            text_layers=text_layers,
        )

    def _extract_components(self, file_data: dict[str, Any]) -> list[FigmaComponent]:
        """Extract component definitions from the file metadata."""
        components: list[FigmaComponent] = []

        # Figma files have a "components" key at the top level
        components_map = file_data.get("components", {})
        if not isinstance(components_map, dict):
            return components

        for comp_id, comp_data in components_map.items():
            if not isinstance(comp_data, dict):
                continue
            components.append(
                FigmaComponent(
                    name=comp_data.get("name", ""),
                    id=str(comp_id),
                    description=comp_data.get("description", ""),
                )
            )

        return components

    def _extract_all_text(self, node: dict[str, Any]) -> list[str]:
        """Recursively extract all text node content from the tree (deduplicated)."""
        texts: list[str] = []
        seen: set[str] = set()
        self._collect_text_recursive(node, texts, seen, depth=0)
        return texts

    def _collect_text_recursive(
        self,
        node: dict[str, Any],
        texts: list[str],
        seen: set[str],
        depth: int,
    ) -> None:
        """Recursively walk the node tree collecting TEXT node characters."""
        if depth > self._max_depth:
            return
        if not isinstance(node, dict):
            return

        # TEXT nodes have a "characters" field with the actual text
        if node.get("type") == "TEXT":
            characters = node.get("characters", "")
            if isinstance(characters, str) and characters.strip():
                normalized = characters.strip()
                if normalized not in seen:
                    seen.add(normalized)
                    texts.append(normalized)

        # Recurse into children
        children = node.get("children", [])
        if isinstance(children, list):
            for child in children:
                self._collect_text_recursive(child, texts, seen, depth + 1)

    def _extract_text_from_node(self, node: dict[str, Any]) -> list[str]:
        """Extract text layers from a specific node subtree."""
        texts: list[str] = []
        seen: set[str] = set()
        self._collect_text_recursive(node, texts, seen, depth=0)
        return texts

    async def _fetch_comments(self, file_key: str) -> list[FigmaComment]:
        """Fetch and parse comments for a file."""
        try:
            raw_comments = await self.get_comments(file_key)
        except IntegrationError:
            # Comments are optional context; don't fail the whole extraction
            _log.warning(
                "figma.comments_fetch_failed",
                extra={"file_key": file_key},
            )
            return []

        comments: list[FigmaComment] = []
        for raw in raw_comments:
            if not isinstance(raw, dict):
                continue
            user = raw.get("user", {})
            author = user.get("handle", "") if isinstance(user, dict) else ""
            message = raw.get("message", "")
            resolved = raw.get("resolved_at") is not None
            if message:
                comments.append(
                    FigmaComment(author=author, message=message, resolved=resolved)
                )
        return comments
