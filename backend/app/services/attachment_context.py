"""Attachment context orchestration service.

Downloads work item attachments, parses documents (PDF/Word), extracts
Figma design context from linked URLs, and returns a unified
AttachmentContext for downstream agent consumption.

This is a Service-layer module: it orchestrates tools (ADO downloads,
document parser, Figma client) but contains no LLM reasoning.
"""

from __future__ import annotations

import logging
from typing import Final

from backend.app.models.attachment import AttachmentContext, FigmaDesignContext, ParsedDocument
from backend.app.services.document_parser import DocumentParserService
from backend.app.tools.azure_devops import WorkItem, WorkItemProvider
from backend.app.tools.figma import FigmaClient
from backend.app.tools.figma_extractor import extract_figma_urls

_log = logging.getLogger(__name__)

_DEFAULT_MAX_ATTACHMENTS: Final[int] = 10
_DEFAULT_MAX_ATTACHMENT_BYTES: Final[int] = 10_000_000
_DEFAULT_MAX_FIGMA_FILES: Final[int] = 5


class AttachmentContextService:
    """Orchestrates attachment download, parsing, and Figma design extraction.

    Gracefully handles failures: one failed attachment or Figma file does not
    block extraction of the remaining artifacts. Errors are collected and
    reported in the result.

    Args:
        work_items: Provider for downloading attachments from Azure DevOps.
        document_parser: Service for extracting text from PDF/Word files.
        figma_client: Optional Figma API client. When None, Figma extraction
            is skipped silently.
        max_attachments: Maximum number of attachments to process per work item.
        max_attachment_bytes: Maximum size per attachment download.
        max_figma_files: Maximum number of Figma files to fetch per work item.
    """

    def __init__(
        self,
        *,
        work_items: WorkItemProvider,
        document_parser: DocumentParserService,
        figma_client: FigmaClient | None = None,
        max_attachments: int = _DEFAULT_MAX_ATTACHMENTS,
        max_attachment_bytes: int = _DEFAULT_MAX_ATTACHMENT_BYTES,
        max_figma_files: int = _DEFAULT_MAX_FIGMA_FILES,
    ) -> None:
        self._work_items = work_items
        self._parser = document_parser
        self._figma = figma_client
        self._max_attachments = max_attachments
        self._max_attachment_bytes = max_attachment_bytes
        self._max_figma_files = max_figma_files

    async def extract_context(self, work_item: WorkItem) -> AttachmentContext:
        """Extract all attachment context from a work item.

        Processes:
          1. PDF/Word attachments: download bytes → parse text
          2. Figma URLs (from description, comments, links): fetch design context

        Args:
            work_item: The Azure DevOps work item to process.

        Returns:
            AttachmentContext with all extracted documents and designs.
        """
        errors: list[str] = []
        parsed_documents: list[ParsedDocument] = []
        figma_designs: list[FigmaDesignContext] = []

        # Count total parseable attachments
        parseable_attachments = [
            att for att in work_item.attachments
            if self._parser.can_parse(att.content_type or "")
        ]
        total_found = len(parseable_attachments) + len(extract_figma_urls(work_item))

        # ── Phase 1: Parse document attachments ──────────────────────────
        for attachment in parseable_attachments[: self._max_attachments]:
            try:
                data = await self._work_items.download_attachment(
                    work_item.id,
                    attachment.id,
                    max_bytes=self._max_attachment_bytes,
                )
                result = await self._parser.parse(
                    data,
                    filename=attachment.name,
                    content_type=attachment.content_type or "application/octet-stream",
                )
                parsed_documents.append(result)
            except Exception as exc:
                error_msg = (
                    f"Failed to process attachment '{attachment.name}' "
                    f"(id={attachment.id}): {type(exc).__name__}: {exc}"
                )
                _log.warning(
                    "attachment_context.download_failed",
                    extra={
                        "work_item_id": work_item.id,
                        "attachment_id": attachment.id,
                        "attachment_name": attachment.name,
                        "error": str(exc),
                    },
                )
                errors.append(error_msg)

        # ── Phase 2: Extract Figma design context ────────────────────────
        if self._figma is not None:
            figma_urls = extract_figma_urls(work_item)
            for url in figma_urls[: self._max_figma_files]:
                try:
                    design = await self._figma.get_design_context(url)
                    figma_designs.append(design)
                except Exception as exc:
                    error_msg = (
                        f"Failed to fetch Figma design from '{url}': "
                        f"{type(exc).__name__}: {exc}"
                    )
                    _log.warning(
                        "attachment_context.figma_failed",
                        extra={
                            "work_item_id": work_item.id,
                            "figma_url": url,
                            "error": str(exc),
                        },
                    )
                    errors.append(error_msg)

        total_parsed = len(parsed_documents) + len(figma_designs)

        _log.info(
            "attachment_context.extracted",
            extra={
                "work_item_id": work_item.id,
                "total_found": total_found,
                "documents_parsed": len(parsed_documents),
                "figma_designs": len(figma_designs),
                "errors": len(errors),
            },
        )

        return AttachmentContext(
            parsed_documents=parsed_documents,
            figma_designs=figma_designs,
            extraction_errors=errors,
            total_attachments_found=total_found,
            total_parsed=total_parsed,
        )
