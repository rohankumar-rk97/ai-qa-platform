"""Embedding provider implementations.

Provides concrete EmbeddingProvider implementations that satisfy the protocol
defined in protocols.py. The architecture supports multiple backends:

  - LiteLLMEmbeddingProvider: Routes through litellm to any supported backend
    (Azure OpenAI, OpenAI, Cohere, local models, etc.)
  - NullEmbeddingProvider: Returns zero vectors; used during development/testing
    when no embedding backend is configured.

Configuration flows through the composition root (Settings → provider instance).
Providers never read environment variables directly.
"""

from __future__ import annotations

import logging
from typing import Any

_log = logging.getLogger(__name__)

# Maximum batch size for embedding requests. Most providers accept up to 2048
# texts per call, but we cap at 100 to stay within rate limits and memory budgets.
_DEFAULT_BATCH_SIZE = 100


class LiteLLMEmbeddingProvider:
    """EmbeddingProvider backed by litellm — routes to any supported embedding backend.

    Uses litellm.aembedding() for async embedding generation. Supports all
    backends that litellm supports: OpenAI, Azure OpenAI, Cohere, Hugging Face,
    Bedrock, Vertex AI, Ollama, etc.

    Configuration is injected at construction time. The provider does not read
    environment variables; all config flows through Settings → composition root → here.

    Args:
        model: Litellm model string (e.g., "azure/text-embedding-3-large",
               "openai/text-embedding-3-small", "cohere/embed-english-v3.0").
        api_key: API key for the embedding backend. None for local models.
        base_url: Custom base URL for OpenAI-compatible endpoints.
        api_version: API version (Azure OpenAI).
        dimension: Output vector dimensionality. Must match the model's output.
        batch_size: Maximum texts per API call.
        timeout: Request timeout in seconds.
        extra_params: Additional litellm parameters.
    """

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        api_version: str | None = None,
        dimension: int = 1536,
        batch_size: int = _DEFAULT_BATCH_SIZE,
        timeout: int = 120,
        extra_params: dict[str, Any] | None = None,
    ) -> None:
        if not model.strip():
            raise ValueError("Embedding model name is required")
        if dimension < 1:
            raise ValueError("dimension must be >= 1")
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")

        self._model = model.strip()
        self._api_key = api_key
        self._base_url = base_url
        self._api_version = api_version
        self._dimension = dimension
        self._batch_size = batch_size
        self._timeout = timeout
        self._extra = extra_params or {}

    @property
    def dimension(self) -> int:
        """The dimensionality of produced embedding vectors."""
        return self._dimension

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of text strings into vectors.

        Handles batching internally: if texts exceeds batch_size, multiple
        API calls are made and results are concatenated in order.

        Args:
            texts: Non-empty list of text strings to embed.

        Returns:
            List of embedding vectors, one per input text.

        Raises:
            ValueError: If texts is empty.
            RuntimeError: If the embedding backend is unavailable.
        """
        if not texts:
            raise ValueError("texts must not be empty")

        import litellm

        all_embeddings: list[list[float]] = []

        for batch_start in range(0, len(texts), self._batch_size):
            batch = texts[batch_start: batch_start + self._batch_size]

            kwargs = self._build_kwargs(batch)
            try:
                response = await litellm.aembedding(**kwargs)
            except Exception as exc:
                _log.error(
                    "Embedding request failed",
                    extra={
                        "model": self._model,
                        "batch_size": len(batch),
                        "batch_start": batch_start,
                        "error": str(exc),
                    },
                )
                raise RuntimeError(
                    f"Embedding backend ({self._model}) unavailable: {exc}"
                ) from exc

            batch_embeddings = self._extract_embeddings(response, expected_count=len(batch))
            all_embeddings.extend(batch_embeddings)

        return all_embeddings

    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string.

        For most models, query and document embeddings use the same process.
        Some models (e.g., Cohere) use different input types; litellm handles
        this via the model routing.

        Args:
            text: The search query text.

        Returns:
            A single embedding vector of length ``self.dimension``.
        """
        results = await self.embed_texts([text])
        return results[0]

    def _build_kwargs(self, texts: list[str]) -> dict[str, Any]:
        """Build litellm.aembedding kwargs for a batch."""
        kwargs: dict[str, Any] = {
            "model": self._model,
            "input": texts,
            "timeout": self._timeout,
            **self._extra,
        }
        if self._api_key:
            kwargs["api_key"] = self._api_key
        if self._base_url:
            kwargs["api_base"] = self._base_url
        if self._api_version:
            kwargs["api_version"] = self._api_version
        return kwargs

    def _extract_embeddings(self, response: object, *, expected_count: int) -> list[list[float]]:
        """Extract embedding vectors from litellm response.

        Args:
            response: The litellm embedding response object.
            expected_count: Expected number of embeddings.

        Returns:
            List of embedding vectors.

        Raises:
            RuntimeError: If response structure is unexpected.
        """
        data = getattr(response, "data", None)
        if data is None:
            raise RuntimeError(
                f"Embedding response from {self._model} has no 'data' attribute"
            )

        embeddings: list[list[float]] = []
        for item in data:
            embedding = getattr(item, "embedding", None)
            if embedding is None:
                raise RuntimeError(
                    f"Embedding item from {self._model} has no 'embedding' attribute"
                )
            embeddings.append(list(embedding))

        if len(embeddings) != expected_count:
            raise RuntimeError(
                f"Expected {expected_count} embeddings from {self._model}, "
                f"got {len(embeddings)}"
            )

        return embeddings


class NullEmbeddingProvider:
    """No-op embedding provider for development and testing.

    Returns zero vectors of the configured dimension. Allows the system to
    boot and run without a real embedding backend configured.

    This is used during:
      - Local development without API keys
      - Unit testing (with network isolation)
      - Initial project setup before embeddings are needed
    """

    def __init__(self, *, dimension: int = 1536) -> None:
        if dimension < 1:
            raise ValueError("dimension must be >= 1")
        self._dimension = dimension

    @property
    def dimension(self) -> int:
        """The dimensionality of produced embedding vectors."""
        return self._dimension

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Return zero vectors for each input text.

        Args:
            texts: Non-empty list of text strings.

        Returns:
            List of zero vectors.

        Raises:
            ValueError: If texts is empty.
        """
        if not texts:
            raise ValueError("texts must not be empty")
        zero_vector = [0.0] * self._dimension
        return [zero_vector for _ in texts]

    async def embed_query(self, text: str) -> list[float]:
        """Return a zero vector for the query.

        Args:
            text: The search query text (unused).

        Returns:
            A zero vector of length ``self.dimension``.
        """
        del text
        return [0.0] * self._dimension
