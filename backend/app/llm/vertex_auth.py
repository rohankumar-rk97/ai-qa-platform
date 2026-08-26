"""Vertex AI token provider — obtains and caches OAuth2 access tokens.

Mirrors the Go implementation pattern: authenticate with a service account JSON
key file, obtain a bearer token, and use the Vertex AI OpenAI-compatible endpoint.

The token is cached and automatically refreshed when it nears expiry.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

# Buffer before actual expiry to avoid edge-case rejections.
_REFRESH_BUFFER_SECONDS = 300  # refresh 5 minutes before expiry


class VertexAITokenProvider:
    """Manages OAuth2 access tokens for Vertex AI from a service account key.

    Args:
        credentials_file: Path to the service account JSON key file.
        scopes: OAuth2 scopes to request. Defaults to cloud-platform.
    """

    def __init__(
        self,
        credentials_file: Path,
        scopes: list[str] | None = None,
    ) -> None:
        self._credentials_file = credentials_file
        self._scopes = scopes or ["https://www.googleapis.com/auth/cloud-platform"]
        self._token: str | None = None
        self._expiry: float = 0.0
        self._project_id: str | None = None
        self._credentials: Any = None

        # Load and parse the credentials file eagerly to fail fast.
        self._load_credentials()

    @property
    def project_id(self) -> str:
        """GCP project ID from the service account key."""
        if not self._project_id:
            raise ValueError("Credentials not loaded — project_id unavailable.")
        return self._project_id

    def get_base_url(self) -> str:
        """Build the Vertex AI OpenAI-compatible endpoint URL.

        Uses the global endpoint pattern matching the Go implementation:
        https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/endpoints/openapi
        """
        return (
            f"https://aiplatform.googleapis.com/v1/projects/"
            f"{self.project_id}/locations/global/endpoints/openapi"
        )

    def get_token(self) -> str:
        """Return a valid access token, refreshing if necessary.

        Returns:
            A bearer access token string.

        Raises:
            RuntimeError: If token refresh fails.
        """
        if self._is_token_valid():
            return self._token  # type: ignore[return-value]
        self._refresh_token()
        return self._token  # type: ignore[return-value]

    def _is_token_valid(self) -> bool:
        """Check if the cached token is still usable."""
        if not self._token:
            return False
        return time.time() < (self._expiry - _REFRESH_BUFFER_SECONDS)

    def _load_credentials(self) -> None:
        """Load and parse the service account JSON file."""
        from google.oauth2 import service_account

        path = self._credentials_file.resolve()
        if not path.exists():
            raise FileNotFoundError(
                f"Vertex AI credentials file not found: {path}. "
                "Set VERTEX_AI_CREDENTIALS_FILE to a valid service account JSON path."
            )

        with open(path) as f:
            creds_data: dict[str, Any] = json.load(f)

        self._project_id = creds_data.get("project_id")
        if not self._project_id:
            raise ValueError(
                f"Service account JSON at {path} is missing 'project_id' field."
            )

        self._credentials = service_account.Credentials.from_service_account_file(
            str(path),
            scopes=self._scopes,
        )
        logger.info(
            "vertex_ai.credentials_loaded",
            project_id=self._project_id,
            service_account=creds_data.get("client_email"),
        )

    def _refresh_token(self) -> None:
        """Refresh the access token using the service account credentials."""
        from google.auth.transport.requests import Request

        try:
            self._credentials.refresh(Request())
            self._token = self._credentials.token
            # google-auth expiry is a datetime; convert to epoch.
            if self._credentials.expiry:
                self._expiry = self._credentials.expiry.timestamp()
            else:
                # Fallback: assume 1 hour validity.
                self._expiry = time.time() + 3600
            logger.debug(
                "vertex_ai.token_refreshed",
                project_id=self._project_id,
                expires_in_seconds=int(self._expiry - time.time()),
            )
        except Exception as exc:
            logger.error(
                "vertex_ai.token_refresh_failed",
                error=str(exc),
                project_id=self._project_id,
            )
            raise RuntimeError(
                f"Failed to refresh Vertex AI access token: {exc}"
            ) from exc
