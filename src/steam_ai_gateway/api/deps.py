from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.core.exceptions import AuthError, ForbiddenError
from steam_ai_gateway.core.security import (
    AdminClaims,
    PlayerClaims,
    decode_access_token,
    decode_admin_access_token,
)
from steam_ai_gateway.db.session import get_db_session
from steam_ai_gateway.services.rate_limit import RateLimitService

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_player(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> PlayerClaims:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthError("Missing bearer token")
    settings = request.app.state.settings
    claims = decode_access_token(credentials.credentials, settings)
    rate_limiter = RateLimitService(request.app.state.redis_client, settings)
    if await rate_limiter.is_blacklisted(claims.app_id, claims.steam_id):
        raise ForbiddenError("Player is blacklisted")
    return claims


async def get_current_admin(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> AdminClaims:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthError("Missing admin bearer token")
    settings = request.app.state.settings
    expected_cv = int(getattr(request.app.state, "admin_credentials_version", 0))
    return decode_admin_access_token(
        credentials.credentials,
        settings,
        expected_credentials_version=expected_cv,
    )


CurrentPlayer = Annotated[PlayerClaims, Depends(get_current_player)]
CurrentAdmin = Annotated[AdminClaims, Depends(get_current_admin)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
