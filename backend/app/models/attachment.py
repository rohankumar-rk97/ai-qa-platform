"""Models for work item attachment content extraction.

Covers parsed document content (PDF, Word), Figma design context,
and the unified attachment context that combines all extracted data
for downstream agent consumption.
"""

from __future__ import annotations

from pydantic import Field

from backend.app.models.common import StrictModel

# ──────────────────────────────────────────────────────────────────────────────
# Document parsing models
# ──────────────────────────────────────────────────────────────────────────────


class ParsedDocument(StrictModel):
    """Extracted text content from a single attachment (PDF or Word)."""

    filename: str
    """Original attachment filename."""

    content_type: str
    """MIME type of the source file."""

    extracted_text: str
    """Plain text extracted from the document."""

    page_count: int | None = None
    """Number of pages (PDF) or sections (Word), when determinable."""

    parse_errors: list[str] = Field(default_factory=list)
    """Non-fatal warnings encountered during parsing (e.g., encrypted pages skipped)."""


# ──────────────────────────────────────────────────────────────────────────────
# Figma design models
# ──────────────────────────────────────────────────────────────────────────────


class FigmaFrame(StrictModel):
    """A single frame (screen/artboard) in a Figma file."""

    name: str
    """Frame display name."""

    id: str
    """Figma node ID."""

    children_names: list[str] = Field(default_factory=list)
    """Names of direct child layers/components."""

    text_layers: list[str] = Field(default_factory=list)
    """Text content from TEXT nodes within this frame."""


class FigmaComponent(StrictModel):
    """A reusable component defined in the Figma file."""

    name: str
    """Component display name."""

    id: str
    """Figma node ID."""

    description: str = ""
    """Component description (from Figma component docs)."""


class FigmaComment(StrictModel):
    """A comment/annotation on the Figma file."""

    author: str
    """Display name of the commenter."""

    message: str
    """Comment text content."""

    resolved: bool = False
    """Whether the comment thread has been resolved."""


class FigmaDesignContext(StrictModel):
    """Extracted design context from a single Figma file."""

    file_name: str
    """Figma file display name."""

    file_key: str
    """Figma file key (from the URL)."""

    url: str
    """Original Figma URL that was processed."""

    frames: list[FigmaFrame] = Field(default_factory=list)
    """Top-level frames (screens/artboards) found in the file."""

    components: list[FigmaComponent] = Field(default_factory=list)
    """Reusable components defined in the file."""

    text_content: list[str] = Field(default_factory=list)
    """All text node content extracted from the file (deduplicated)."""

    comments: list[FigmaComment] = Field(default_factory=list)
    """Comments/annotations on the file."""

    annotations: list[str] = Field(default_factory=list)
    """Extracted annotation text (from comment threads or sticky notes)."""


# ──────────────────────────────────────────────────────────────────────────────
# Unified attachment context
# ──────────────────────────────────────────────────────────────────────────────


class AttachmentContext(StrictModel):
    """Combined extracted context from all work item attachments and linked designs."""

    parsed_documents: list[ParsedDocument] = Field(default_factory=list)
    """Text extracted from PDF/Word attachments."""

    figma_designs: list[FigmaDesignContext] = Field(default_factory=list)
    """Design context extracted from linked Figma files."""

    extraction_errors: list[str] = Field(default_factory=list)
    """Errors encountered during extraction (non-fatal, for observability)."""

    total_attachments_found: int = 0
    """Total number of attachments detected on the work item."""

    total_parsed: int = 0
    """Number of attachments successfully parsed."""
