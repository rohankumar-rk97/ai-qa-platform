from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

import httpx
import jwt
from backend.app.core.config import Settings, get_settings
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    subject: str
    roles: frozenset[str]


class EntraTokenValidator:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._jwks_client = jwt.PyJWKClient(
            f"https://login.microsoftonline.com/{settings.azure_tenant_id}/discovery/v2.0/keys"
        )

    def validate(self, token: str) -> Principal:
        signing_key = self._jwks_client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=self._settings.azure_client_id,
            issuer=f"https://login.microsoftonline.com/{self._settings.azure_tenant_id}/v2.0",
        )
        return Principal(
            subject=str(claims["sub"]),
            roles=frozenset(claims.get("roles", [])),
        )


async def current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    if not settings.api_auth_enabled and settings.app_env.value in {"development", "test"}:
        return Principal(subject="local-developer", roles=frozenset({"qa.admin"}))
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
    try:
        return EntraTokenValidator(settings).validate(credentials.credentials)
    except (jwt.PyJWTError, httpx.HTTPError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token"
        ) from exc


def require_role(role: str) -> Callable[[Principal], Awaitable[Principal]]:
    async def dependency(
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> Principal:
        if role not in principal.roles and "qa.admin" not in principal.roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
        return principal

    return dependency
