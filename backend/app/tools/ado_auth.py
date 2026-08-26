"""Resolve Azure DevOps credentials: PAT preferred, host-auth in development."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from typing import Literal

from backend.app.core.config import Settings
from backend.app.core.constants import Environment
from backend.app.core.exceptions import ConfigurationError

# Azure DevOps resource ID for Azure AD access tokens.
_ADO_AAD_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"


AuthMode = Literal["pat", "bearer"]


@dataclass(frozen=True, slots=True)
class AdoCredential:
    mode: AuthMode
    secret: str


def _token_from_azure_identity() -> str | None:
    try:
        from azure.core.exceptions import ClientAuthenticationError
        from azure.identity import DefaultAzureCredential
    except ImportError:
        return None
    import logging

    identity_log = logging.getLogger("azure.identity")
    previous_level = identity_log.level
    identity_log.setLevel(logging.CRITICAL)
    try:
        # Prefer silent credentials; avoid interactive browser and noisy IMDS probes
        # when running on a developer laptop without Azure config.
        credential = DefaultAzureCredential(
            exclude_interactive_browser_credential=True,
            exclude_managed_identity_credential=True,
            exclude_visual_studio_code_credential=True,
        )
        token = credential.get_token(f"{_ADO_AAD_RESOURCE}/.default")
        return token.token.strip() or None
    except (ClientAuthenticationError, Exception):
        return None
    finally:
        identity_log.setLevel(previous_level)


def _token_from_az_cli() -> str | None:
    az = shutil.which("az")
    if az is None:
        return None
    try:
        completed = subprocess.run(  # noqa: S603 — fixed argv, absolute az from PATH
            [
                az,
                "account",
                "get-access-token",
                "--resource",
                _ADO_AAD_RESOURCE,
                "-o",
                "json",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None
    token = payload.get("accessToken")
    return token.strip() if isinstance(token, str) and token.strip() else None


def resolve_ado_credential(settings: Settings) -> AdoCredential:
    if settings.azure_devops_pat is not None:
        secret = settings.azure_devops_pat.get_secret_value().strip()
        if secret:
            return AdoCredential(mode="pat", secret=secret)

    if settings.app_env not in {Environment.DEVELOPMENT, Environment.TEST}:
        raise ConfigurationError(
            "AZURE_DEVOPS_PAT is required outside development/test "
            "(host az login is not used in staging/production)"
        )

    # Prefer az CLI first (common on TBO laptops); fall back to Azure Identity.
    token = _token_from_az_cli() or _token_from_azure_identity()
    if not token:
        raise ConfigurationError(
            "No Azure DevOps credential: set AZURE_DEVOPS_PAT or run `az login` "
            "(and ensure DefaultAzureCredential / az can mint an ADO token)"
        )
    return AdoCredential(mode="bearer", secret=token)