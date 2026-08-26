"""Unit tests for Figma URL extraction from work items."""

from __future__ import annotations

import pytest

from backend.app.tools.azure_devops import (
    AttachmentMetadata,
    LinkedWorkItem,
    WorkItem,
    WorkItemComment,
)
from backend.app.tools.figma_extractor import extract_figma_urls


def _work_item(
    *,
    description: str = "",
    comments: list[WorkItemComment] | None = None,
    linked_items: list[LinkedWorkItem] | None = None,
    attachments: list[AttachmentMetadata] | None = None,
) -> WorkItem:
    """Build a minimal WorkItem for testing."""
    return WorkItem(
        id=12345,
        revision=1,
        work_item_type="User Story",
        title="Test Story",
        state="Active",
        description=description,
        comments=comments or [],
        linked_items=linked_items or [],
        attachments=attachments or [],
    )


class TestExtractFigmaUrls:
    def test_empty_work_item(self) -> None:
        wi = _work_item()
        assert extract_figma_urls(wi) == []

    def test_figma_url_in_description_plain_text(self) -> None:
        wi = _work_item(
            description="Please implement the design: https://www.figma.com/file/abc123/Login-Page"
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert "figma.com/file/abc123/Login-Page" in urls[0]

    def test_figma_url_in_description_html_href(self) -> None:
        wi = _work_item(
            description='See design: <a href="https://www.figma.com/design/def456/Dashboard">Figma</a>'
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert "figma.com/design/def456/Dashboard" in urls[0]

    def test_figma_url_with_html_entities(self) -> None:
        wi = _work_item(
            description="Link: https://www.figma.com/file/abc123/Design?node-id=5&amp;mode=design"
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        # HTML entity should be decoded
        assert "&amp;" not in urls[0]
        assert "&mode=design" in urls[0] or "node-id=5" in urls[0]

    def test_figma_url_in_comments(self) -> None:
        wi = _work_item(
            comments=[
                WorkItemComment(
                    id=1,
                    text="Updated design: https://www.figma.com/proto/ghi789/Prototype",
                ),
                WorkItemComment(id=2, text="No figma link here"),
            ]
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert "figma.com/proto/ghi789/Prototype" in urls[0]

    def test_figma_url_in_linked_items(self) -> None:
        wi = _work_item(
            linked_items=[
                LinkedWorkItem(
                    relation="Hyperlink",
                    url="https://www.figma.com/file/xyz999/Component-Library",
                ),
                LinkedWorkItem(
                    relation="System.LinkTypes.Hierarchy-Forward",
                    url="https://dev.azure.com/org/project/_workitems/123",
                ),
            ]
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert "figma.com/file/xyz999/Component-Library" in urls[0]

    def test_figma_url_in_attachment_name(self) -> None:
        wi = _work_item(
            attachments=[
                AttachmentMetadata(
                    id="aaaa-bbbb-cccc",
                    name="https://www.figma.com/file/att123/Wireframe",
                    url="https://dev.azure.com/_apis/wit/attachments/aaaa-bbbb-cccc",
                    size_bytes=1024,
                ),
            ]
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert "figma.com/file/att123/Wireframe" in urls[0]

    def test_deduplication_same_url_multiple_sources(self) -> None:
        figma_url = "https://www.figma.com/file/abc123/Design"
        wi = _work_item(
            description=f"Design: {figma_url}",
            comments=[WorkItemComment(id=1, text=f"See {figma_url}")],
            linked_items=[LinkedWorkItem(relation="Hyperlink", url=figma_url)],
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1

    def test_multiple_distinct_urls(self) -> None:
        wi = _work_item(
            description=(
                "Login: https://www.figma.com/file/aaa111/Login\n"
                "Dashboard: https://www.figma.com/design/bbb222/Dashboard"
            )
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 2
        assert any("aaa111" in u for u in urls)
        assert any("bbb222" in u for u in urls)

    def test_http_url_normalized_to_https(self) -> None:
        wi = _work_item(
            description="http://www.figma.com/file/abc123/Design"
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert urls[0].startswith("https://")

    def test_url_with_trailing_punctuation_stripped(self) -> None:
        wi = _work_item(
            description="Check this design: https://www.figma.com/file/abc123/Design."
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert not urls[0].endswith(".")

    def test_no_false_positives_for_non_figma_urls(self) -> None:
        wi = _work_item(
            description=(
                "See https://google.com/figma-alternative and "
                "https://notfigma.com/file/abc123/test and "
                "just the word figma mentioned"
            )
        )
        urls = extract_figma_urls(wi)
        assert urls == []

    def test_url_with_node_id_query_param(self) -> None:
        wi = _work_item(
            description="https://www.figma.com/file/abc123/Design?node-id=12-34&mode=design"
        )
        urls = extract_figma_urls(wi)
        assert len(urls) == 1
        assert "node-id" in urls[0]
