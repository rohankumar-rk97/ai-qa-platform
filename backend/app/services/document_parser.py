"""Document parser service for extracting text from PDF and Word attachments.

Stateless service that accepts raw file bytes + content type and returns
structured extracted text. Parsing runs in thread pools to avoid blocking
the async event loop.

Supported formats:
  - application/pdf (via pypdf)
  - application/vnd.openxmlformats-officedocument.wordprocessingml.document (via python-docx)
  - application/msword (legacy .doc — returns unsupported notice)
"""

from __future__ import annotations

import asyncio
import io
import logging
from typing import Final

from backend.app.models.attachment import ParsedDocument

_log = logging.getLogger(__name__)

# MIME types we can parse.
_PDF_TYPES: Final[frozenset[str]] = frozenset({"application/pdf"})
_DOCX_TYPES: Final[frozenset[str]] = frozenset({
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
})
_LEGACY_DOC_TYPES: Final[frozenset[str]] = frozenset({"application/msword"})

_SUPPORTED_TYPES: Final[frozenset[str]] = _PDF_TYPES | _DOCX_TYPES | _LEGACY_DOC_TYPES

# Default maximum file size (10 MB).
_DEFAULT_MAX_BYTES: Final[int] = 10_000_000


class DocumentParserService:
    """Parse PDF and Word documents into extracted text.

    Args:
        max_bytes: Maximum file size in bytes to accept. Files larger than this
            are rejected with an error message in the result (not an exception).
    """

    def __init__(self, *, max_bytes: int = _DEFAULT_MAX_BYTES) -> None:
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        self._max_bytes = max_bytes

    @property
    def supported_content_types(self) -> frozenset[str]:
        """Content types this parser can handle."""
        return _SUPPORTED_TYPES

    def can_parse(self, content_type: str) -> bool:
        """Check if the given content type is supported."""
        return content_type.lower().strip() in _SUPPORTED_TYPES

    async def parse(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str,
    ) -> ParsedDocument:
        """Parse a document and extract text content.

        This method never raises on parse failures — it returns a ParsedDocument
        with error information in `parse_errors` and empty `extracted_text`.

        Args:
            data: Raw file bytes.
            filename: Original filename (for metadata).
            content_type: MIME type of the file.

        Returns:
            ParsedDocument with extracted text or error details.
        """
        normalized_type = content_type.lower().strip()

        # Size check
        if len(data) > self._max_bytes:
            return ParsedDocument(
                filename=filename,
                content_type=normalized_type,
                extracted_text="",
                parse_errors=[
                    f"File exceeds maximum size ({len(data):,} bytes > {self._max_bytes:,} bytes)"
                ],
            )

        # Empty file
        if not data:
            return ParsedDocument(
                filename=filename,
                content_type=normalized_type,
                extracted_text="",
                parse_errors=["File is empty (0 bytes)"],
            )

        # Route to parser
        if normalized_type in _PDF_TYPES:
            return await asyncio.to_thread(self._parse_pdf, data, filename, normalized_type)
        if normalized_type in _DOCX_TYPES:
            return await asyncio.to_thread(self._parse_docx, data, filename, normalized_type)
        if normalized_type in _LEGACY_DOC_TYPES:
            return ParsedDocument(
                filename=filename,
                content_type=normalized_type,
                extracted_text="",
                parse_errors=[
                    "Legacy .doc format is not supported. "
                    "Please convert to .docx for text extraction."
                ],
            )

        return ParsedDocument(
            filename=filename,
            content_type=normalized_type,
            extracted_text="",
            parse_errors=[f"Unsupported content type: {normalized_type}"],
        )

    def _parse_pdf(self, data: bytes, filename: str, content_type: str) -> ParsedDocument:
        """Extract text from a PDF file (runs in thread)."""
        try:
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
        except ImportError:
            return ParsedDocument(
                filename=filename,
                content_type=content_type,
                extracted_text="",
                parse_errors=["pypdf is not installed; cannot parse PDF files"],
            )

        errors: list[str] = []
        try:
            reader = PdfReader(io.BytesIO(data))
        except PdfReadError as exc:
            return ParsedDocument(
                filename=filename,
                content_type=content_type,
                extracted_text="",
                parse_errors=[f"Failed to read PDF: {exc}"],
            )
        except Exception as exc:
            _log.warning(
                "document_parser.pdf_read_error",
                extra={"file_name": filename, "error": str(exc)},
            )
            return ParsedDocument(
                filename=filename,
                content_type=content_type,
                extracted_text="",
                parse_errors=[f"Unexpected error reading PDF: {type(exc).__name__}: {exc}"],
            )

        # Check for encryption
        if reader.is_encrypted:
            try:
                # Try empty password (some PDFs are "encrypted" with no password)
                if not reader.decrypt(""):
                    return ParsedDocument(
                        filename=filename,
                        content_type=content_type,
                        extracted_text="",
                        parse_errors=["PDF is password-protected and cannot be read"],
                    )
            except Exception:
                return ParsedDocument(
                    filename=filename,
                    content_type=content_type,
                    extracted_text="",
                    parse_errors=["PDF is password-protected and cannot be read"],
                )

        # Extract text from each page
        text_parts: list[str] = []
        page_count = len(reader.pages)
        for i, page in enumerate(reader.pages):
            try:
                page_text = page.extract_text() or ""
                if page_text.strip():
                    text_parts.append(page_text)
            except Exception as exc:
                errors.append(f"Failed to extract text from page {i + 1}: {exc}")

        extracted = "\n\n".join(text_parts).strip()
        if not extracted and not errors:
            errors.append("PDF contains no extractable text (may be image-based)")

        return ParsedDocument(
            filename=filename,
            content_type=content_type,
            extracted_text=extracted,
            page_count=page_count,
            parse_errors=errors,
        )

    def _parse_docx(self, data: bytes, filename: str, content_type: str) -> ParsedDocument:
        """Extract text from a Word .docx file (runs in thread)."""
        try:
            from docx import Document as DocxDocument
            from docx.opc.exceptions import PackageNotFoundError
        except ImportError:
            return ParsedDocument(
                filename=filename,
                content_type=content_type,
                extracted_text="",
                parse_errors=["python-docx is not installed; cannot parse Word files"],
            )

        from zipfile import BadZipFile

        errors: list[str] = []
        try:
            doc = DocxDocument(io.BytesIO(data))
        except (PackageNotFoundError, BadZipFile):
            return ParsedDocument(
                filename=filename,
                content_type=content_type,
                extracted_text="",
                parse_errors=["File is not a valid .docx document"],
            )
        except Exception as exc:
            _log.warning(
                "document_parser.docx_read_error",
                extra={"file_name": filename, "error": str(exc)},
            )
            return ParsedDocument(
                filename=filename,
                content_type=content_type,
                extracted_text="",
                parse_errors=[f"Failed to read Word document: {type(exc).__name__}: {exc}"],
            )

        # Extract paragraphs
        text_parts: list[str] = []
        for paragraph in doc.paragraphs:
            text = paragraph.text.strip()
            if text:
                text_parts.append(text)

        # Extract text from tables
        for table in doc.tables:
            for row in table.rows:
                row_texts = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if row_texts:
                    text_parts.append(" | ".join(row_texts))

        extracted = "\n".join(text_parts).strip()
        section_count = len(doc.sections) if doc.sections else None

        if not extracted:
            errors.append("Word document contains no extractable text")

        return ParsedDocument(
            filename=filename,
            content_type=content_type,
            extracted_text=extracted,
            page_count=section_count,
            parse_errors=errors,
        )
