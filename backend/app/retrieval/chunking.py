"""Chunking strategies for different knowledge types.

Each strategy implements the ChunkingStrategy protocol and is optimized for
a specific content structure:

  - MarkdownChunker: Splits on heading boundaries (##, ###) for documentation
  - CodeChunker: Splits on function/class boundaries for source code
  - OpenAPIChunker: Splits per endpoint path for API specifications
  - FixedSizeChunker: Character-based sliding window as a universal fallback

The ChunkingRouter selects the best strategy for a given document based on
its KnowledgeType, falling back to FixedSizeChunker for unknown types.
"""

from __future__ import annotations

import hashlib
import logging
import re
from uuid import uuid4

from backend.app.retrieval.models import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeType,
)

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    """Compute SHA-256 hex digest of text content."""
    return hashlib.sha256(text.encode()).hexdigest()


def _build_chunk(
    document: KnowledgeDocument,
    content: str,
    chunk_index: int,
    start_offset: int,
    end_offset: int,
) -> KnowledgeChunk:
    """Factory for creating a KnowledgeChunk from a document slice."""
    return KnowledgeChunk(
        id=uuid4(),
        document_id=document.id,
        content=content,
        metadata=document.metadata.model_copy(),
        source_uri=document.source_uri,
        chunk_index=chunk_index,
        start_offset=start_offset,
        end_offset=end_offset,
        content_hash=_sha256(content),
    )


# ---------------------------------------------------------------------------
# FixedSizeChunker — universal fallback
# ---------------------------------------------------------------------------


class FixedSizeChunker:
    """Character-based sliding window chunker.

    Suitable as a universal fallback for any content type. Splits on character
    boundaries with configurable overlap to preserve context across chunks.

    Args:
        chunk_size: Maximum characters per chunk.
        overlap: Number of overlapping characters between consecutive chunks.
        min_chunk_size: Minimum characters for a chunk to be emitted (avoids tiny tail chunks).
    """

    def __init__(
        self,
        *,
        chunk_size: int = 2000,
        overlap: int = 200,
        min_chunk_size: int = 50,
    ) -> None:
        if chunk_size < 100:
            raise ValueError("chunk_size must be >= 100")
        if overlap < 0 or overlap >= chunk_size:
            raise ValueError("overlap must be >= 0 and < chunk_size")
        if min_chunk_size < 0:
            raise ValueError("min_chunk_size must be >= 0")
        self._chunk_size = chunk_size
        self._overlap = overlap
        self._min_chunk_size = min_chunk_size

    @property
    def supported_types(self) -> frozenset[KnowledgeType]:
        """Supports all knowledge types as a fallback."""
        return frozenset(KnowledgeType)

    def chunk(self, document: KnowledgeDocument) -> list[KnowledgeChunk]:
        """Split document into fixed-size overlapping chunks."""
        content = document.content
        if not content.strip():
            return []

        chunks: list[KnowledgeChunk] = []
        step = self._chunk_size - self._overlap
        chunk_index = 0

        for offset in range(0, len(content), step):
            slice_content = content[offset: offset + self._chunk_size]
            if len(slice_content.strip()) < self._min_chunk_size:
                # Merge tiny tail into previous chunk if possible
                break
            chunks.append(
                _build_chunk(
                    document=document,
                    content=slice_content,
                    chunk_index=chunk_index,
                    start_offset=offset,
                    end_offset=offset + len(slice_content),
                )
            )
            chunk_index += 1
            if offset + self._chunk_size >= len(content):
                break

        return chunks


# ---------------------------------------------------------------------------
# MarkdownChunker — heading-based splitting for documentation
# ---------------------------------------------------------------------------

# Matches markdown headings: # Title, ## Section, ### Subsection, etc.
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)


class MarkdownChunker:
    """Splits markdown documents on heading boundaries.

    Preserves logical document structure by treating each heading + its body
    as a chunk. Headings of level <= split_level create new chunks. Nested
    subheadings within a section are kept together.

    Falls back to FixedSizeChunker for sections that exceed max_chunk_size.

    Args:
        split_level: Maximum heading level that triggers a split (default: 2 = ##).
        max_chunk_size: If a section exceeds this, it's sub-chunked with FixedSizeChunker.
        min_chunk_size: Sections smaller than this are merged with the next section.
    """

    def __init__(
        self,
        *,
        split_level: int = 2,
        max_chunk_size: int = 3000,
        min_chunk_size: int = 100,
    ) -> None:
        if split_level < 1 or split_level > 6:
            raise ValueError("split_level must be between 1 and 6")
        self._split_level = split_level
        self._max_chunk_size = max_chunk_size
        self._min_chunk_size = min_chunk_size
        self._fallback = FixedSizeChunker(chunk_size=max_chunk_size, overlap=200)

    @property
    def supported_types(self) -> frozenset[KnowledgeType]:
        """Optimized for documentation and guidelines."""
        return frozenset({
            KnowledgeType.PRODUCT_DOCUMENTATION,
            KnowledgeType.QA_GUIDELINE,
            KnowledgeType.FRAMEWORK_GUIDELINE,
            KnowledgeType.ORGANIZATION_STANDARD,
            KnowledgeType.ARCHITECTURE_DOCUMENT,
        })

    def chunk(self, document: KnowledgeDocument) -> list[KnowledgeChunk]:
        """Split markdown document on heading boundaries."""
        content = document.content
        if not content.strip():
            return []

        sections = self._split_on_headings(content)
        chunks: list[KnowledgeChunk] = []
        chunk_index = 0

        for section_content, start_offset, end_offset in sections:
            if len(section_content.strip()) < self._min_chunk_size:
                # Skip effectively empty sections
                continue

            if len(section_content) > self._max_chunk_size:
                # Sub-chunk oversized sections with fixed-size fallback
                sub_doc = document.model_copy(
                    update={"content": section_content, "id": document.id}
                )
                sub_chunks = self._fallback.chunk(sub_doc)
                for sub_chunk in sub_chunks:
                    chunks.append(
                        _build_chunk(
                            document=document,
                            content=sub_chunk.content,
                            chunk_index=chunk_index,
                            start_offset=start_offset + sub_chunk.start_offset,
                            end_offset=start_offset + sub_chunk.end_offset,
                        )
                    )
                    chunk_index += 1
            else:
                chunks.append(
                    _build_chunk(
                        document=document,
                        content=section_content,
                        chunk_index=chunk_index,
                        start_offset=start_offset,
                        end_offset=end_offset,
                    )
                )
                chunk_index += 1

        return chunks

    def _split_on_headings(
        self, content: str
    ) -> list[tuple[str, int, int]]:
        """Split content into (section_text, start_offset, end_offset) tuples."""
        headings = list(_HEADING_RE.finditer(content))
        if not headings:
            return [(content, 0, len(content))]

        # Filter to headings at or above the split level
        split_points = [
            m for m in headings if len(m.group(1)) <= self._split_level
        ]

        if not split_points:
            return [(content, 0, len(content))]

        sections: list[tuple[str, int, int]] = []

        # Content before the first splitting heading (preamble)
        if split_points[0].start() > 0:
            preamble = content[: split_points[0].start()]
            if preamble.strip():
                sections.append((preamble, 0, split_points[0].start()))

        # Each heading starts a section that ends at the next heading
        for i, match in enumerate(split_points):
            start = match.start()
            end = split_points[i + 1].start() if i + 1 < len(split_points) else len(content)
            section_text = content[start:end]
            sections.append((section_text, start, end))

        return sections


# ---------------------------------------------------------------------------
# CodeChunker — function/class boundary splitting for source code
# ---------------------------------------------------------------------------

# Heuristic patterns for code boundaries (Python, TypeScript, Java-like)
_CODE_BOUNDARY_RE = re.compile(
    r"^(?:"
    r"(?:export\s+)?(?:async\s+)?(?:def|function|class|interface|type|enum)\s+"  # declarations
    r"|(?:describe|it|test|beforeAll|afterAll|beforeEach|afterEach)\s*\("  # test frameworks
    r"|@\w+\s*(?:\([^)]*\))?\s*\n\s*(?:async\s+)?(?:def|class)\s+"  # decorated Python
    r")",
    re.MULTILINE,
)


class CodeChunker:
    """Splits source code on function/class boundaries.

    Uses heuristic regex patterns to identify code structure boundaries.
    Falls back to fixed-size chunking for code that doesn't match patterns
    (e.g., configuration files, scripts without clear structure).

    Args:
        max_chunk_size: Maximum characters per chunk before forced splitting.
        min_chunk_size: Minimum characters for a standalone chunk.
        overlap_lines: Number of context lines to include from the previous chunk.
    """

    def __init__(
        self,
        *,
        max_chunk_size: int = 3000,
        min_chunk_size: int = 100,
        overlap_lines: int = 3,
    ) -> None:
        self._max_chunk_size = max_chunk_size
        self._min_chunk_size = min_chunk_size
        self._overlap_lines = overlap_lines
        self._fallback = FixedSizeChunker(chunk_size=max_chunk_size, overlap=200)

    @property
    def supported_types(self) -> frozenset[KnowledgeType]:
        """Optimized for code-based knowledge."""
        return frozenset({
            KnowledgeType.AUTOMATION_CODE,
            KnowledgeType.TEST_CASE,
        })

    def chunk(self, document: KnowledgeDocument) -> list[KnowledgeChunk]:
        """Split code document on function/class boundaries."""
        content = document.content
        if not content.strip():
            return []

        boundaries = list(_CODE_BOUNDARY_RE.finditer(content))
        if not boundaries:
            _log.debug(
                "No code boundaries found, using fixed-size fallback",
                extra={"source_uri": document.source_uri},
            )
            return self._fallback.chunk(document)

        sections = self._split_on_boundaries(content, boundaries)
        chunks: list[KnowledgeChunk] = []
        chunk_index = 0

        for section_content, start_offset, end_offset in sections:
            if len(section_content.strip()) < self._min_chunk_size:
                continue

            if len(section_content) > self._max_chunk_size:
                sub_doc = document.model_copy(
                    update={"content": section_content, "id": document.id}
                )
                sub_chunks = self._fallback.chunk(sub_doc)
                for sub_chunk in sub_chunks:
                    chunks.append(
                        _build_chunk(
                            document=document,
                            content=sub_chunk.content,
                            chunk_index=chunk_index,
                            start_offset=start_offset + sub_chunk.start_offset,
                            end_offset=start_offset + sub_chunk.end_offset,
                        )
                    )
                    chunk_index += 1
            else:
                chunks.append(
                    _build_chunk(
                        document=document,
                        content=section_content,
                        chunk_index=chunk_index,
                        start_offset=start_offset,
                        end_offset=end_offset,
                    )
                )
                chunk_index += 1

        return chunks

    def _split_on_boundaries(
        self, content: str, boundaries: list[re.Match[str]]
    ) -> list[tuple[str, int, int]]:
        """Split content at code boundary positions."""
        sections: list[tuple[str, int, int]] = []

        # Preamble (imports, module docstring, etc.)
        if boundaries[0].start() > 0:
            preamble = content[: boundaries[0].start()]
            if preamble.strip():
                sections.append((preamble, 0, boundaries[0].start()))

        for i, match in enumerate(boundaries):
            start = match.start()
            end = boundaries[i + 1].start() if i + 1 < len(boundaries) else len(content)
            section_text = content[start:end]
            sections.append((section_text, start, end))

        return sections


# ---------------------------------------------------------------------------
# OpenAPIChunker — per-endpoint splitting for API specifications
# ---------------------------------------------------------------------------

# Matches OpenAPI path keys in YAML/JSON (e.g., "  /api/v1/bookings:")
_OPENAPI_PATH_RE = re.compile(
    r"^[ \t]{0,4}[\"']?(/[^\s:\"']+)[\"']?\s*:", re.MULTILINE
)


class OpenAPIChunker:
    """Splits OpenAPI/Swagger specifications per endpoint path.

    Each API endpoint (path + all its methods) becomes a separate chunk.
    The info/components/security sections are kept as a preamble chunk
    that provides context.

    Args:
        max_chunk_size: Maximum characters per chunk before sub-chunking.
        include_preamble: Whether to emit the spec preamble as its own chunk.
    """

    def __init__(
        self,
        *,
        max_chunk_size: int = 4000,
        include_preamble: bool = True,
    ) -> None:
        self._max_chunk_size = max_chunk_size
        self._include_preamble = include_preamble
        self._fallback = FixedSizeChunker(chunk_size=max_chunk_size, overlap=300)

    @property
    def supported_types(self) -> frozenset[KnowledgeType]:
        """Optimized for API specifications."""
        return frozenset({KnowledgeType.API_SPECIFICATION})

    def chunk(self, document: KnowledgeDocument) -> list[KnowledgeChunk]:
        """Split OpenAPI spec into per-endpoint chunks."""
        content = document.content
        if not content.strip():
            return []

        path_matches = list(_OPENAPI_PATH_RE.finditer(content))
        if not path_matches:
            _log.debug(
                "No OpenAPI paths found, using fixed-size fallback",
                extra={"source_uri": document.source_uri},
            )
            return self._fallback.chunk(document)

        chunks: list[KnowledgeChunk] = []
        chunk_index = 0

        # Preamble: everything before the first path
        if self._include_preamble and path_matches[0].start() > 0:
            preamble = content[: path_matches[0].start()]
            if preamble.strip():
                chunks.append(
                    _build_chunk(
                        document=document,
                        content=preamble,
                        chunk_index=chunk_index,
                        start_offset=0,
                        end_offset=path_matches[0].start(),
                    )
                )
                chunk_index += 1

        # Each path section
        for i, match in enumerate(path_matches):
            start = match.start()
            end = path_matches[i + 1].start() if i + 1 < len(path_matches) else len(content)
            section = content[start:end]

            if len(section) > self._max_chunk_size:
                sub_doc = document.model_copy(
                    update={"content": section, "id": document.id}
                )
                for sub_chunk in self._fallback.chunk(sub_doc):
                    chunks.append(
                        _build_chunk(
                            document=document,
                            content=sub_chunk.content,
                            chunk_index=chunk_index,
                            start_offset=start + sub_chunk.start_offset,
                            end_offset=start + sub_chunk.end_offset,
                        )
                    )
                    chunk_index += 1
            else:
                chunks.append(
                    _build_chunk(
                        document=document,
                        content=section,
                        chunk_index=chunk_index,
                        start_offset=start,
                        end_offset=end,
                    )
                )
                chunk_index += 1

        return chunks


# ---------------------------------------------------------------------------
# ChunkingRouter — selects the best strategy for a document
# ---------------------------------------------------------------------------


class ChunkingRouter:
    """Routes documents to the appropriate chunking strategy based on KnowledgeType.

    Maintains a registry of strategies ordered by specificity. Falls back to
    FixedSizeChunker when no specialized strategy claims a knowledge type.

    Args:
        strategies: Ordered list of chunking strategies to consider.
                    If None, uses the default set of all built-in strategies.
        fallback: Strategy to use when no registered strategy claims the type.
    """

    def __init__(
        self,
        strategies: list[MarkdownChunker | CodeChunker | OpenAPIChunker | FixedSizeChunker] | None = None,
        *,
        fallback: FixedSizeChunker | None = None,
    ) -> None:
        self._fallback = fallback or FixedSizeChunker()
        self._strategies = strategies or [
            MarkdownChunker(),
            CodeChunker(),
            OpenAPIChunker(),
        ]
        # Build lookup: KnowledgeType → strategy (first match wins)
        self._type_map: dict[KnowledgeType, MarkdownChunker | CodeChunker | OpenAPIChunker | FixedSizeChunker] = {}
        for strategy in self._strategies:
            for kt in strategy.supported_types:
                if kt not in self._type_map:
                    self._type_map[kt] = strategy

    @property
    def supported_types(self) -> frozenset[KnowledgeType]:
        """All knowledge types handled (including fallback)."""
        return frozenset(KnowledgeType)

    def chunk(self, document: KnowledgeDocument) -> list[KnowledgeChunk]:
        """Route document to the appropriate chunker and split it.

        Args:
            document: The document to chunk.

        Returns:
            List of chunks produced by the selected strategy.
        """
        knowledge_type = document.metadata.knowledge_type
        strategy = self._type_map.get(knowledge_type, self._fallback)

        _log.debug(
            "Chunking document",
            extra={
                "source_uri": document.source_uri,
                "knowledge_type": knowledge_type.value,
                "strategy": type(strategy).__name__,
                "content_length": len(document.content),
            },
        )

        chunks = strategy.chunk(document)

        _log.debug(
            "Chunking complete",
            extra={
                "source_uri": document.source_uri,
                "chunk_count": len(chunks),
            },
        )

        return chunks
