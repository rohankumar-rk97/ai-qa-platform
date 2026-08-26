"""Knowledge search service — high-level search interface for agents and services.

Combines embedding, vector search, and priority-based reranking into a single
call that returns results ready for agent consumption. This is the primary
interface that the rest of the application uses to query the knowledge base.

Features:
  - Semantic similarity search via vector embeddings
  - Metadata filtering (knowledge type, repository, framework, etc.)
  - Priority-based reranking (organization standards > framework > code > docs)
  - Approval-status boosting (approved content ranks higher)
  - Conversion to KnowledgeItem format for existing agent compatibility
  - Graceful degradation when embedding provider is unavailable
"""

from __future__ import annotations

import logging

from backend.app.models.common import KnowledgeItem
from backend.app.retrieval.models import (
    KNOWLEDGE_PRIORITY,
    ApprovalStatus,
    KnowledgeType,
    RetrievalQuery,
    RetrievalResult,
)
from backend.app.retrieval.protocols import EmbeddingProvider, KnowledgeStore

_log = logging.getLogger(__name__)

# Score boost applied to approved content when prioritize_approved is True.
_APPROVAL_BOOST = 0.05

# Score boost per priority level (index 0 = highest priority type).
# E.g., ORGANIZATION_STANDARD gets +0.04, FRAMEWORK_GUIDELINE gets +0.035, etc.
_PRIORITY_BOOST_PER_LEVEL = 0.005
_MAX_PRIORITY_BOOST = 0.04


class KnowledgeSearchService:
    """High-level knowledge search service.

    Orchestrates the full search pipeline:
      1. Embed the query text into a vector
      2. Execute vector similarity search with metadata filters
      3. Apply priority-based reranking
      4. Filter by minimum score threshold
      5. Return ranked results

    This service satisfies the KnowledgeSearch protocol defined in protocols.py.

    Args:
        embedder: Provider for generating query embeddings.
        store: Knowledge store for vector similarity search.
    """

    def __init__(
        self,
        *,
        embedder: EmbeddingProvider,
        store: KnowledgeStore,
    ) -> None:
        self._embedder = embedder
        self._store = store

    async def search(self, query: RetrievalQuery) -> list[RetrievalResult]:
        """Execute a knowledge search with full pipeline.

        Pipeline: embed query → vector search → rerank by priority → filter by score.

        Args:
            query: Structured search request with filters and preferences.

        Returns:
            Ranked results respecting knowledge priority ordering and
            approval status preferences. Results are sorted by adjusted score
            (descending).

        Raises:
            RuntimeError: If embedding provider is unavailable.
        """
        _log.info(
            "knowledge_search.executing",
            extra={
                "query_length": len(query.query),
                "knowledge_types": (
                    [kt.value for kt in query.knowledge_types]
                    if query.knowledge_types
                    else None
                ),
                "repository": query.repository,
                "framework": query.framework,
                "limit": query.limit,
            },
        )

        # Step 1: Embed the query
        query_vector = await self._embedder.embed_query(query.query)

        # Step 2: Vector similarity search with metadata filters
        # Request more results than needed to allow for reranking and filtering
        fetch_limit = min(query.limit * 3, 100)
        expanded_query = query.model_copy(update={"limit": fetch_limit})
        raw_results = await self._store.search(expanded_query, query_vector)

        if not raw_results:
            _log.info("knowledge_search.no_results")
            return []

        # Step 3: Apply priority-based reranking
        reranked = self._rerank(raw_results, prioritize_approved=query.prioritize_approved)

        # Step 4: Filter by minimum score threshold
        filtered = [r for r in reranked if r.score >= query.min_score]

        # Step 5: Trim to requested limit
        results = filtered[: query.limit]

        _log.info(
            "knowledge_search.complete",
            extra={
                "raw_count": len(raw_results),
                "reranked_count": len(reranked),
                "filtered_count": len(filtered),
                "returned_count": len(results),
            },
        )

        return results

    async def search_for_agent(self, query: RetrievalQuery) -> list[KnowledgeItem]:
        """Search and return results in the KnowledgeItem format used by agents.

        Convenience method that wraps ``search()`` and converts results via
        ``RetrievalResult.to_knowledge_item()``. This bridges the retrieval
        layer with the existing agent interface without requiring agents to
        know about the retrieval internals.

        Args:
            query: Structured search request.

        Returns:
            List of KnowledgeItem instances ready for agent consumption.
        """
        results = await self.search(query)
        return [result.to_knowledge_item() for result in results]

    async def search_similar_tests(
        self,
        *,
        requirement_text: str,
        repository: str | None = None,
        framework: str | None = None,
        limit: int = 10,
    ) -> list[KnowledgeItem]:
        """Find existing tests similar to a requirement.

        Specialized search for the automation agent's first step: discovering
        existing patterns before generating new code.

        Args:
            requirement_text: Natural language description of what to test.
            repository: Scope to a specific automation repository.
            framework: Filter by automation framework (e.g., 'playwright', 'pytest').
            limit: Maximum results to return.

        Returns:
            KnowledgeItems from existing test cases and automation code.
        """
        query = RetrievalQuery(
            query=requirement_text,
            knowledge_types=[KnowledgeType.TEST_CASE, KnowledgeType.AUTOMATION_CODE],
            repository=repository,
            framework=framework,
            approval_status=ApprovalStatus.APPROVED,
            limit=limit,
        )
        return await self.search_for_agent(query)

    async def search_framework_patterns(
        self,
        *,
        query_text: str,
        repository: str | None = None,
        framework: str | None = None,
        limit: int = 10,
    ) -> list[KnowledgeItem]:
        """Find framework conventions and coding standards.

        Specialized search for understanding how the automation framework
        is structured — utilities, base classes, fixtures, page objects, etc.

        Args:
            query_text: What pattern to search for (e.g., "page object base class").
            repository: Scope to a specific repository.
            framework: Filter by framework.
            limit: Maximum results to return.

        Returns:
            KnowledgeItems from framework guidelines, organization standards,
            and existing automation code.
        """
        query = RetrievalQuery(
            query=query_text,
            knowledge_types=[
                KnowledgeType.FRAMEWORK_GUIDELINE,
                KnowledgeType.ORGANIZATION_STANDARD,
                KnowledgeType.AUTOMATION_CODE,
            ],
            repository=repository,
            framework=framework,
            limit=limit,
        )
        return await self.search_for_agent(query)

    async def search_api_specs(
        self,
        *,
        query_text: str,
        product: str | None = None,
        limit: int = 10,
    ) -> list[KnowledgeItem]:
        """Find API specification details for a given query.

        Used by agents when generating API automation to understand endpoint
        structure, request/response schemas, and authentication patterns.

        Args:
            query_text: What API to search for (e.g., "booking creation endpoint").
            product: Filter by product/module.
            limit: Maximum results to return.

        Returns:
            KnowledgeItems from API specifications.
        """
        query = RetrievalQuery(
            query=query_text,
            knowledge_types=[KnowledgeType.API_SPECIFICATION],
            product=product,
            limit=limit,
        )
        return await self.search_for_agent(query)

    async def search_bootstrap_knowledge(
        self,
        *,
        query_text: str,
        limit: int = 15,
    ) -> list[KnowledgeItem]:
        """Search Phase 1 bootstrap knowledge (no repo code required).

        Returns results from documentation, guidelines, and standards — the
        knowledge types available before any automation code exists.

        Args:
            query_text: Search query.
            limit: Maximum results to return.

        Returns:
            KnowledgeItems from bootstrap-phase knowledge types.
        """
        query = RetrievalQuery(
            query=query_text,
            knowledge_types=[
                KnowledgeType.ORGANIZATION_STANDARD,
                KnowledgeType.FRAMEWORK_GUIDELINE,
                KnowledgeType.QA_GUIDELINE,
                KnowledgeType.ARCHITECTURE_DOCUMENT,
                KnowledgeType.PRODUCT_DOCUMENTATION,
                KnowledgeType.API_SPECIFICATION,
            ],
            limit=limit,
        )
        return await self.search_for_agent(query)

    # ------------------------------------------------------------------
    # Reranking
    # ------------------------------------------------------------------

    def _rerank(
        self,
        results: list[RetrievalResult],
        *,
        prioritize_approved: bool = True,
    ) -> list[RetrievalResult]:
        """Apply priority-based reranking to search results.

        Adjusts scores based on:
          1. Knowledge type priority (ORGANIZATION_STANDARD > FRAMEWORK_GUIDELINE > ...)
          2. Approval status (approved content gets a score boost)

        The adjustments are small (max ~0.09) so they influence ordering among
        similarly-scored results without overriding strong semantic matches.

        Args:
            results: Raw results from vector search.
            prioritize_approved: Whether to boost approved content.

        Returns:
            Results with adjusted scores, sorted descending.
        """
        # Build priority lookup: KnowledgeType → priority index
        priority_lookup: dict[KnowledgeType, int] = {
            kt: idx for idx, kt in enumerate(KNOWLEDGE_PRIORITY)
        }

        adjusted: list[RetrievalResult] = []
        for result in results:
            boost = 0.0

            # Priority boost based on knowledge type ordering
            type_index = priority_lookup.get(result.metadata.knowledge_type, len(KNOWLEDGE_PRIORITY))
            priority_boost = max(
                0.0, _MAX_PRIORITY_BOOST - (type_index * _PRIORITY_BOOST_PER_LEVEL)
            )
            boost += priority_boost

            # Approval status boost
            if prioritize_approved and result.metadata.approval_status == ApprovalStatus.APPROVED:
                boost += _APPROVAL_BOOST

            # Apply boost, capping at 1.0
            adjusted_score = min(1.0, result.score + boost)
            adjusted.append(result.model_copy(update={"score": adjusted_score}))

        # Sort by adjusted score descending
        adjusted.sort(key=lambda r: r.score, reverse=True)
        return adjusted
