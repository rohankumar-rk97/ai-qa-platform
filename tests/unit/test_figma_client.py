"""Unit tests for the Figma API client tool."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.app.core.exceptions import ConfigurationError, IntegrationError
from backend.app.models.attachment import FigmaDesignContext
from backend.app.tools.figma import FigmaClient, parse_figma_url


# ──────────────────────────────────────────────────────────────────────────────
# URL parsing tests
# ──────────────────────────────────────────────────────────────────────────────


class TestParseFigmaUrl:
    def test_file_url(self) -> None:
        result = parse_figma_url("https://www.figma.com/file/abc123XYZ/My-Design")
        assert result is not None
        assert result == ("abc123XYZ", None)

    def test_design_url(self) -> None:
        result = parse_figma_url("https://www.figma.com/design/def456/Login-Page")
        assert result is not None
        assert result == ("def456", None)

    def test_proto_url(self) -> None:
        result = parse_figma_url("https://www.figma.com/proto/ghi789/Prototype")
        assert result is not None
        assert result == ("ghi789", None)

    def test_url_with_node_id_dash(self) -> None:
        result = parse_figma_url(
            "https://www.figma.com/file/abc123/Design?node-id=12-34"
        )
        assert result is not None
        assert result == ("abc123", "12:34")

    def test_url_with_node_id_colon_encoded(self) -> None:
        result = parse_figma_url(
            "https://www.figma.com/file/abc123/Design?node-id=12%3A34"
        )
        assert result is not None
        assert result == ("abc123", "12:34")

    def test_url_without_www(self) -> None:
        result = parse_figma_url("https://figma.com/file/abc123/Design")
        assert result is not None
        assert result == ("abc123", None)

    def test_invalid_url_returns_none(self) -> None:
        assert parse_figma_url("https://google.com/something") is None
        assert parse_figma_url("not a url") is None
        assert parse_figma_url("") is None

    def test_http_url(self) -> None:
        result = parse_figma_url("http://www.figma.com/file/abc123/Design")
        assert result is not None
        assert result == ("abc123", None)

    def test_url_with_extra_path(self) -> None:
        result = parse_figma_url(
            "https://www.figma.com/file/abc123/Design-System?type=design&node-id=5-100&mode=design"
        )
        assert result is not None
        assert result == ("abc123", "5:100")


# ──────────────────────────────────────────────────────────────────────────────
# Client construction
# ──────────────────────────────────────────────────────────────────────────────


class TestFigmaClientInit:
    def test_empty_token_raises(self) -> None:
        with pytest.raises(ConfigurationError, match="access token"):
            FigmaClient("")

    def test_whitespace_token_raises(self) -> None:
        with pytest.raises(ConfigurationError, match="access token"):
            FigmaClient("   ")

    def test_valid_token_creates_client(self) -> None:
        client = FigmaClient("figd_test_token_123")
        assert client is not None


# ──────────────────────────────────────────────────────────────────────────────
# Mock transport for HTTP responses
# ──────────────────────────────────────────────────────────────────────────────


class MockTransport(httpx.AsyncBaseTransport):
    """Mock transport that returns pre-configured responses."""

    def __init__(self, responses: dict[str, httpx.Response]) -> None:
        self._responses = responses

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        for pattern, response in self._responses.items():
            if pattern in path:
                return response
        return httpx.Response(404, json={"status": 404, "err": "Not found"})


def _make_file_response(
    file_name: str = "Test Design",
    frames: list[dict[str, Any]] | None = None,
    components: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a Figma /v1/files response body."""
    default_frames = frames or [
        {
            "id": "1:1",
            "name": "Login Screen",
            "type": "FRAME",
            "children": [
                {"id": "1:2", "name": "Username Input", "type": "RECTANGLE"},
                {"id": "1:3", "name": "Password Input", "type": "RECTANGLE"},
                {
                    "id": "1:4",
                    "name": "Login Button Text",
                    "type": "TEXT",
                    "characters": "Sign In",
                },
                {
                    "id": "1:5",
                    "name": "Welcome Message",
                    "type": "TEXT",
                    "characters": "Welcome back!",
                },
            ],
        },
        {
            "id": "2:1",
            "name": "Dashboard",
            "type": "FRAME",
            "children": [
                {"id": "2:2", "name": "Navigation", "type": "GROUP"},
                {
                    "id": "2:3",
                    "name": "Title",
                    "type": "TEXT",
                    "characters": "Dashboard Overview",
                },
            ],
        },
    ]

    return {
        "name": file_name,
        "document": {
            "id": "0:0",
            "name": "Document",
            "type": "DOCUMENT",
            "children": [
                {
                    "id": "0:1",
                    "name": "Page 1",
                    "type": "CANVAS",
                    "children": default_frames,
                }
            ],
        },
        "components": components or {
            "100:1": {"name": "Button/Primary", "description": "Primary action button"},
            "100:2": {"name": "Input/Text", "description": "Standard text input field"},
        },
    }


def _make_comments_response(
    comments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a Figma /v1/files/{key}/comments response body."""
    default_comments = comments or [
        {
            "id": "1",
            "message": "The login button should be blue",
            "user": {"handle": "designer@team.com"},
            "resolved_at": None,
        },
        {
            "id": "2",
            "message": "Fixed alignment issue",
            "user": {"handle": "dev@team.com"},
            "resolved_at": "2024-01-15T10:00:00Z",
        },
    ]
    return {"comments": default_comments}


# ──────────────────────────────────────────────────────────────────────────────
# get_design_context integration tests (with mocked HTTP)
# ──────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def figma_client() -> FigmaClient:
    """Client with mock transport returning standard responses."""
    transport = MockTransport(
        {
            "/v1/files/abc123/comments": httpx.Response(
                200, json=_make_comments_response()
            ),
            "/v1/files/abc123": httpx.Response(200, json=_make_file_response()),
        }
    )
    return FigmaClient("figd_test_token", transport=transport)


@pytest.mark.asyncio
async def test_get_design_context_full_file(figma_client: FigmaClient) -> None:
    result = await figma_client.get_design_context(
        "https://www.figma.com/file/abc123/My-Design"
    )
    assert isinstance(result, FigmaDesignContext)
    assert result.file_name == "Test Design"
    assert result.file_key == "abc123"
    assert result.url == "https://www.figma.com/file/abc123/My-Design"

    # Frames
    assert len(result.frames) == 2
    assert result.frames[0].name == "Login Screen"
    assert "Username Input" in result.frames[0].children_names
    assert "Sign In" in result.frames[0].text_layers
    assert "Welcome back!" in result.frames[0].text_layers
    assert result.frames[1].name == "Dashboard"

    # Components
    assert len(result.components) == 2
    component_names = {c.name for c in result.components}
    assert "Button/Primary" in component_names
    assert "Input/Text" in component_names

    # Text content (all text across file)
    assert "Sign In" in result.text_content
    assert "Welcome back!" in result.text_content
    assert "Dashboard Overview" in result.text_content

    # Comments
    assert len(result.comments) == 2
    assert result.comments[0].message == "The login button should be blue"
    assert result.comments[0].resolved is False
    assert result.comments[1].resolved is True

    # Annotations (only unresolved comments)
    assert "The login button should be blue" in result.annotations
    assert "Fixed alignment issue" not in result.annotations


@pytest.mark.asyncio
async def test_get_design_context_invalid_url() -> None:
    client = FigmaClient("figd_test_token")
    with pytest.raises(IntegrationError, match="Invalid Figma URL"):
        await client.get_design_context("https://google.com/not-figma")
    await client.close()


@pytest.mark.asyncio
async def test_get_design_context_with_node_id() -> None:
    """When a node-id is specified, the client fetches specific nodes."""
    node_response = {
        "name": "Specific Design",
        "nodes": {
            "5:100": {
                "document": {
                    "id": "5:100",
                    "name": "Login Frame",
                    "type": "FRAME",
                    "children": [
                        {
                            "id": "5:101",
                            "name": "Submit",
                            "type": "TEXT",
                            "characters": "Log In",
                        }
                    ],
                }
            }
        },
        "components": {},
    }
    transport = MockTransport(
        {
            "/v1/files/abc123/nodes": httpx.Response(200, json=node_response),
            "/v1/files/abc123/comments": httpx.Response(200, json=_make_comments_response()),
        }
    )
    client = FigmaClient("figd_test_token", transport=transport)
    result = await client.get_design_context(
        "https://www.figma.com/file/abc123/Design?node-id=5-100"
    )
    # Node-specific fetch should still extract text
    assert "Log In" in result.text_content
    await client.close()


# ──────────────────────────────────────────────────────────────────────────────
# Error handling
# ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_invalid_token_returns_403() -> None:
    transport = MockTransport(
        {
            "/v1/files/": httpx.Response(403, json={"status": 403, "err": "Forbidden"}),
        }
    )
    client = FigmaClient("bad_token", transport=transport)
    with pytest.raises(IntegrationError, match="invalid or expired"):
        await client.get_design_context("https://www.figma.com/file/abc123/Design")
    await client.close()


@pytest.mark.asyncio
async def test_file_not_found_returns_404() -> None:
    transport = MockTransport(
        {
            "/v1/files/": httpx.Response(404, json={"status": 404, "err": "Not found"}),
        }
    )
    client = FigmaClient("figd_token", transport=transport)
    with pytest.raises(IntegrationError, match="not found"):
        await client.get_design_context("https://www.figma.com/file/missing123/Design")
    await client.close()


@pytest.mark.asyncio
async def test_comments_failure_degrades_gracefully() -> None:
    """If comments fetch fails, design context is still returned without comments."""
    transport = MockTransport(
        {
            "/v1/files/abc123/comments": httpx.Response(500, json={"err": "Server error"}),
            "/v1/files/abc123": httpx.Response(200, json=_make_file_response()),
        }
    )
    client = FigmaClient("figd_token", transport=transport)
    result = await client.get_design_context(
        "https://www.figma.com/file/abc123/Design"
    )
    # File data should be present, comments should be empty
    assert result.file_name == "Test Design"
    assert len(result.frames) == 2
    assert result.comments == []
    assert result.annotations == []
    await client.close()


# ──────────────────────────────────────────────────────────────────────────────
# Recursive text extraction
# ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_text_extraction_deduplicates() -> None:
    """Same text appearing multiple times should be deduplicated."""
    file_data = _make_file_response(
        frames=[
            {
                "id": "1:1",
                "name": "Frame1",
                "type": "FRAME",
                "children": [
                    {"id": "1:2", "type": "TEXT", "name": "t1", "characters": "Duplicate"},
                    {"id": "1:3", "type": "TEXT", "name": "t2", "characters": "Duplicate"},
                    {"id": "1:4", "type": "TEXT", "name": "t3", "characters": "Unique"},
                ],
            }
        ]
    )
    transport = MockTransport(
        {
            "/v1/files/abc123/comments": httpx.Response(
                200, json=_make_comments_response(comments=[])
            ),
            "/v1/files/abc123": httpx.Response(200, json=file_data),
        }
    )
    client = FigmaClient("figd_token", transport=transport)
    result = await client.get_design_context(
        "https://www.figma.com/file/abc123/Design"
    )
    assert result.text_content.count("Duplicate") == 1
    assert "Unique" in result.text_content
    await client.close()


@pytest.mark.asyncio
async def test_max_depth_limits_traversal() -> None:
    """Deep nesting beyond max_depth should not crash."""
    # Build a deeply nested structure
    node: dict[str, Any] = {"id": "deep", "type": "TEXT", "name": "deep", "characters": "Deep text"}
    for i in range(15):
        node = {"id": f"level-{i}", "type": "GROUP", "name": f"Level {i}", "children": [node]}

    file_data = _make_file_response(
        frames=[{"id": "1:1", "name": "DeepFrame", "type": "FRAME", "children": [node]}]
    )
    transport = MockTransport(
        {
            "/v1/files/abc123/comments": httpx.Response(
                200, json=_make_comments_response(comments=[])
            ),
            "/v1/files/abc123": httpx.Response(200, json=file_data),
        }
    )
    # max_depth=5 means the deeply nested TEXT node should NOT be found
    client = FigmaClient("figd_token", max_depth=5, transport=transport)
    result = await client.get_design_context(
        "https://www.figma.com/file/abc123/Design"
    )
    # The text is 15 levels deep but max_depth is 5, so it shouldn't be extracted
    assert "Deep text" not in result.text_content
    await client.close()
