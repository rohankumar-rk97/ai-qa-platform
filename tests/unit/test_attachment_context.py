"""Unit tests for the attachment context orchestration service."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from backend.app.core.exceptions import IntegrationError
from backend.app.models.attachment import (
    AttachmentContext,
    FigmaComment,
    FigmaComponent,
    FigmaDesignContext,
    FigmaFrame,
    ParsedDocument,
)
from backend.app.services.attachment_context import AttachmentContextService
from backend.app.services.document_parser import DocumentParserService
from backend.app.tools.azure_devops import AttachmentMetadata, WorkItem, WorkItemComment
from backend.app.tools.figma import FigmaClient


# ──────────────────────────────────────────────────────────────────────────────
# Fixtures
# ──────────────────────────────────────────────────────────────────────────────


def _work_item(
    *,
    description: str = "Story description",
    attachments: list[AttachmentMetadata] | None = None,
    comments: list[WorkItemComment] | None = None,
) -> WorkItem:
    return WorkItem(
        id=42,
        revision=1,
        work_item_type="User Story",
        title="Test Story",
        state="Active",
        description=description,
        attachments=attachments or [],
        comments=comments or [],
    )


def _pdf_attachment(name: str = "spec.pdf", att_id: str = "11111111-1111-1111-1111-111111111111") -> AttachmentMetadata:
    return AttachmentMetadata(
        id=att_id,
        name=name,
        url=f"https://dev.azure.com/_apis/wit/attachments/{att_id}",
        size_bytes=5000,
        content_type="application/pdf",
    )


def _docx_attachment(name: str = "requirements.docx", att_id: str = "22222222-2222-2222-2222-222222222222") -> AttachmentMetadata:
    return AttachmentMetadata(
        id=att_id,
        name=name,
        url=f"https://dev.azure.com/_apis/wit/attachments/{att_id}",
        size_bytes=3000,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


def _image_attachment() -> AttachmentMetadata:
    return AttachmentMetadata(
        id="33333333-3333-3333-3333-333333333333",
        name="screenshot.png",
        url="https://dev.azure.com/_apis/wit/attachments/33333333",
        size_bytes=100000,
        content_type="image/png",
    )


@pytest.fixture
def mock_work_items() -> AsyncMock:
    provider = AsyncMock()
    provider.download_attachment = AsyncMock(return_value=b"fake pdf bytes")
    return provider


@pytest.fixture
def parser() -> DocumentParserService:
    return DocumentParserService(max_bytes=10_000_000)


@pytest.fixture
def mock_figma() -> AsyncMock:
    client = AsyncMock(spec=FigmaClient)
    client.get_design_context = AsyncMock(
        return_value=FigmaDesignContext(
            file_name="Login Design",
            file_key="abc123",
            url="https://www.figma.com/file/abc123/Design",
            frames=[FigmaFrame(name="Login", id="1:1")],
            components=[FigmaComponent(name="Button", id="100:1")],
            text_content=["Sign In", "Welcome"],
            comments=[FigmaComment(author="designer", message="Use blue button")],
            annotations=["Use blue button"],
        )
    )
    return client


# ──────────────────────────────────────────────────────────────────────────────
# Tests: Empty / no attachments
# ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_empty_work_item_returns_empty_context(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
    )
    wi = _work_item()
    result = await service.extract_context(wi)

    assert isinstance(result, AttachmentContext)
    assert result.parsed_documents == []
    assert result.figma_designs == []
    assert result.extraction_errors == []
    assert result.total_attachments_found == 0
    assert result.total_parsed == 0


@pytest.mark.asyncio
async def test_image_attachments_skipped(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    """Non-parseable attachments (images, etc.) should be ignored."""
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
    )
    wi = _work_item(attachments=[_image_attachment()])
    result = await service.extract_context(wi)

    assert result.parsed_documents == []
    assert result.total_attachments_found == 0
    mock_work_items.download_attachment.assert_not_called()


# ──────────────────────────────────────────────────────────────────────────────
# Tests: Document parsing
# ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pdf_attachment_downloaded_and_parsed(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    """PDF attachment should be downloaded and parsed (even if parse returns errors for fake bytes)."""
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
    )
    wi = _work_item(attachments=[_pdf_attachment()])
    result = await service.extract_context(wi)

    # Download was called
    mock_work_items.download_attachment.assert_called_once_with(
        42, "11111111-1111-1111-1111-111111111111", max_bytes=10_000_000
    )
    # Should have one parsed document (even if parsing had errors due to fake bytes)
    assert len(result.parsed_documents) == 1
    assert result.parsed_documents[0].filename == "spec.pdf"
    assert result.total_parsed == 1


@pytest.mark.asyncio
async def test_download_failure_captured_as_error(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    """When download fails, error is captured but service doesn't crash."""
    mock_work_items.download_attachment = AsyncMock(
        side_effect=IntegrationError("Download failed")
    )
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
    )
    wi = _work_item(attachments=[_pdf_attachment()])
    result = await service.extract_context(wi)

    assert result.parsed_documents == []
    assert len(result.extraction_errors) == 1
    assert "Download failed" in result.extraction_errors[0]
    assert result.total_parsed == 0


@pytest.mark.asyncio
async def test_multiple_attachments_processed(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    """Multiple parseable attachments should all be processed."""
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
    )
    wi = _work_item(attachments=[_pdf_attachment(), _docx_attachment()])
    result = await service.extract_context(wi)

    assert mock_work_items.download_attachment.call_count == 2
    assert len(result.parsed_documents) == 2


@pytest.mark.asyncio
async def test_max_attachments_enforced(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    """Only max_attachments are processed; rest are skipped."""
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
        max_attachments=1,
    )
    wi = _work_item(attachments=[_pdf_attachment(), _docx_attachment()])
    result = await service.extract_context(wi)

    # Only 1 should be downloaded
    assert mock_work_items.download_attachment.call_count == 1
    assert len(result.parsed_documents) == 1


# ──────────────────────────────────────────────────────────────────────────────
# Tests: Figma extraction
# ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_figma_urls_extracted_and_fetched(
    mock_work_items: AsyncMock, parser: DocumentParserService, mock_figma: AsyncMock
) -> None:
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
        figma_client=mock_figma,
    )
    wi = _work_item(
        description="See design: https://www.figma.com/file/abc123/Login"
    )
    result = await service.extract_context(wi)

    mock_figma.get_design_context.assert_called_once()
    assert len(result.figma_designs) == 1
    assert result.figma_designs[0].file_name == "Login Design"
    assert result.total_parsed == 1


@pytest.mark.asyncio
async def test_figma_skipped_when_no_client(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    """When figma_client is None, Figma extraction is silently skipped."""
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
        figma_client=None,
    )
    wi = _work_item(
        description="See design: https://www.figma.com/file/abc123/Login"
    )
    result = await service.extract_context(wi)

    assert result.figma_designs == []
    # URL still counts toward total found
    assert result.total_attachments_found == 1


@pytest.mark.asyncio
async def test_figma_failure_captured_as_error(
    mock_work_items: AsyncMock, parser: DocumentParserService
) -> None:
    """When Figma API fails, error is captured but service doesn't crash."""
    mock_figma = AsyncMock(spec=FigmaClient)
    mock_figma.get_design_context = AsyncMock(
        side_effect=IntegrationError("Figma token expired", status_code=403)
    )
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
        figma_client=mock_figma,
    )
    wi = _work_item(
        description="Design: https://www.figma.com/file/abc123/Login"
    )
    result = await service.extract_context(wi)

    assert result.figma_designs == []
    assert len(result.extraction_errors) == 1
    assert "Figma token expired" in result.extraction_errors[0]


@pytest.mark.asyncio
async def test_max_figma_files_enforced(
    mock_work_items: AsyncMock, parser: DocumentParserService, mock_figma: AsyncMock
) -> None:
    """Only max_figma_files URLs are fetched."""
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
        figma_client=mock_figma,
        max_figma_files=1,
    )
    wi = _work_item(
        description=(
            "Design 1: https://www.figma.com/file/aaa111/First\n"
            "Design 2: https://www.figma.com/file/bbb222/Second"
        )
    )
    result = await service.extract_context(wi)

    assert mock_figma.get_design_context.call_count == 1
    assert len(result.figma_designs) == 1


# ──────────────────────────────────────────────────────────────────────────────
# Tests: Combined document + Figma
# ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_combined_documents_and_figma(
    mock_work_items: AsyncMock, parser: DocumentParserService, mock_figma: AsyncMock
) -> None:
    """Both document attachments and Figma URLs should be extracted together."""
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
        figma_client=mock_figma,
    )
    wi = _work_item(
        description="Design: https://www.figma.com/file/abc123/Login",
        attachments=[_pdf_attachment()],
    )
    result = await service.extract_context(wi)

    assert len(result.parsed_documents) == 1
    assert len(result.figma_designs) == 1
    assert result.total_attachments_found == 2  # 1 PDF + 1 Figma URL
    assert result.total_parsed == 2
    assert result.extraction_errors == []


@pytest.mark.asyncio
async def test_partial_failure_still_returns_successes(
    mock_work_items: AsyncMock, parser: DocumentParserService, mock_figma: AsyncMock
) -> None:
    """If one attachment fails and one succeeds, both are reported correctly."""
    # First call succeeds, second fails
    mock_work_items.download_attachment = AsyncMock(
        side_effect=[b"fake bytes", IntegrationError("Network error")]
    )
    service = AttachmentContextService(
        work_items=mock_work_items,
        document_parser=parser,
        figma_client=mock_figma,
    )
    wi = _work_item(
        description="Design: https://www.figma.com/file/abc123/Login",
        attachments=[
            _pdf_attachment("good.pdf", "11111111-1111-1111-1111-111111111111"),
            _docx_attachment("bad.docx", "22222222-2222-2222-2222-222222222222"),
        ],
    )
    result = await service.extract_context(wi)

    # One doc parsed, one failed, one Figma success
    assert len(result.parsed_documents) == 1
    assert result.parsed_documents[0].filename == "good.pdf"
    assert len(result.figma_designs) == 1
    assert len(result.extraction_errors) == 1
    assert "Network error" in result.extraction_errors[0]
