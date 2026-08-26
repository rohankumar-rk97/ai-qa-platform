"""Unit tests for the document parser service."""

from __future__ import annotations

import io

import pytest

from backend.app.models.attachment import ParsedDocument
from backend.app.services.document_parser import DocumentParserService


@pytest.fixture
def parser() -> DocumentParserService:
    return DocumentParserService(max_bytes=10_000_000)


@pytest.fixture
def small_parser() -> DocumentParserService:
    """Parser with a 100-byte limit for testing size enforcement."""
    return DocumentParserService(max_bytes=100)


# ──────────────────────────────────────────────────────────────────────────────
# PDF parsing
# ──────────────────────────────────────────────────────────────────────────────


def _make_pdf_bytes(text: str = "Hello from PDF") -> bytes:
    """Create a minimal valid PDF with the given text using pypdf."""
    from pypdf import PdfWriter
    from pypdf._page import PageObject
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        NumberObject,
    )

    writer = PdfWriter()
    page = PageObject.create_blank_page(width=612, height=792)

    # Build a minimal content stream that renders text.
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
    stream = DecodedStreamObject()
    stream.set_data(content.encode("latin-1"))

    # Minimal font dictionary
    font_dict = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    resources = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): font_dict}
            ),
        }
    )
    page[NameObject("/Resources")] = resources
    page[NameObject("/Contents")] = stream

    writer.add_page(page)

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_parse_pdf_extracts_text(parser: DocumentParserService) -> None:
    pdf_bytes = _make_pdf_bytes("Test document content")
    result = await parser.parse(
        pdf_bytes, filename="test.pdf", content_type="application/pdf"
    )
    assert isinstance(result, ParsedDocument)
    assert result.filename == "test.pdf"
    assert result.content_type == "application/pdf"
    assert "Test document content" in result.extracted_text
    assert result.page_count == 1
    assert result.parse_errors == []


@pytest.mark.asyncio
async def test_parse_pdf_empty_file(parser: DocumentParserService) -> None:
    result = await parser.parse(
        b"", filename="empty.pdf", content_type="application/pdf"
    )
    assert result.extracted_text == ""
    assert "empty" in result.parse_errors[0].lower()


@pytest.mark.asyncio
async def test_parse_pdf_corrupt_bytes(parser: DocumentParserService) -> None:
    result = await parser.parse(
        b"not a real pdf", filename="corrupt.pdf", content_type="application/pdf"
    )
    assert result.extracted_text == ""
    assert len(result.parse_errors) > 0


@pytest.mark.asyncio
async def test_parse_pdf_oversized(small_parser: DocumentParserService) -> None:
    pdf_bytes = _make_pdf_bytes("Some text")
    result = await small_parser.parse(
        pdf_bytes, filename="big.pdf", content_type="application/pdf"
    )
    assert result.extracted_text == ""
    assert "exceeds maximum size" in result.parse_errors[0]


# ──────────────────────────────────────────────────────────────────────────────
# Word (.docx) parsing
# ──────────────────────────────────────────────────────────────────────────────


def _make_docx_bytes(paragraphs: list[str] | None = None) -> bytes:
    """Create a minimal .docx with the given paragraphs using python-docx."""
    from docx import Document

    doc = Document()
    for text in paragraphs or ["Hello from Word document"]:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_parse_docx_extracts_text(parser: DocumentParserService) -> None:
    docx_bytes = _make_docx_bytes(["First paragraph", "Second paragraph"])
    result = await parser.parse(
        docx_bytes,
        filename="test.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert isinstance(result, ParsedDocument)
    assert result.filename == "test.docx"
    assert "First paragraph" in result.extracted_text
    assert "Second paragraph" in result.extracted_text
    assert result.parse_errors == []


@pytest.mark.asyncio
async def test_parse_docx_with_table(parser: DocumentParserService) -> None:
    from docx import Document

    doc = Document()
    doc.add_paragraph("Intro text")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Header 1"
    table.rows[0].cells[1].text = "Header 2"
    table.rows[1].cells[0].text = "Cell A"
    table.rows[1].cells[1].text = "Cell B"
    buf = io.BytesIO()
    doc.save(buf)

    result = await parser.parse(
        buf.getvalue(),
        filename="table.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert "Header 1" in result.extracted_text
    assert "Cell A" in result.extracted_text


@pytest.mark.asyncio
async def test_parse_docx_empty_content(parser: DocumentParserService) -> None:
    from docx import Document

    doc = Document()
    buf = io.BytesIO()
    doc.save(buf)

    result = await parser.parse(
        buf.getvalue(),
        filename="empty.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert result.extracted_text == ""
    assert any("no extractable text" in e for e in result.parse_errors)


@pytest.mark.asyncio
async def test_parse_docx_corrupt_bytes(parser: DocumentParserService) -> None:
    result = await parser.parse(
        b"not a docx file",
        filename="corrupt.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert result.extracted_text == ""
    assert len(result.parse_errors) > 0


@pytest.mark.asyncio
async def test_parse_docx_oversized(small_parser: DocumentParserService) -> None:
    docx_bytes = _make_docx_bytes(["Some paragraph"])
    result = await small_parser.parse(
        docx_bytes,
        filename="big.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert result.extracted_text == ""
    assert "exceeds maximum size" in result.parse_errors[0]


# ──────────────────────────────────────────────────────────────────────────────
# Unsupported / legacy formats
# ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_parse_legacy_doc_returns_unsupported(parser: DocumentParserService) -> None:
    result = await parser.parse(
        b"\xd0\xcf\x11\xe0old doc data",
        filename="legacy.doc",
        content_type="application/msword",
    )
    assert result.extracted_text == ""
    assert "not supported" in result.parse_errors[0].lower()


@pytest.mark.asyncio
async def test_parse_unknown_content_type(parser: DocumentParserService) -> None:
    result = await parser.parse(
        b"random bytes",
        filename="image.png",
        content_type="image/png",
    )
    assert result.extracted_text == ""
    assert "unsupported content type" in result.parse_errors[0].lower()


# ──────────────────────────────────────────────────────────────────────────────
# Service behavior
# ──────────────────────────────────────────────────────────────────────────────


def test_can_parse_supported_types(parser: DocumentParserService) -> None:
    assert parser.can_parse("application/pdf") is True
    assert parser.can_parse(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ) is True
    assert parser.can_parse("application/msword") is True
    assert parser.can_parse("image/png") is False
    assert parser.can_parse("text/plain") is False


def test_invalid_max_bytes_raises() -> None:
    with pytest.raises(ValueError, match="positive"):
        DocumentParserService(max_bytes=0)
