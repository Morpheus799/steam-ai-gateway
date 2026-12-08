from dataclasses import replace
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.core.exceptions import AuthError
from steam_ai_gateway.core.security import (
    AdminClaims,
    PlayerClaims,
    decode_access_token,
    decode_admin_access_token,
)
from steam_ai_gateway.db.session import get_db_session
from steam_ai_gateway.services.token_store import PlayerTokenStore

bearer_scheme = HTTPBearer(auto_error=False)


async def _authenticate_player(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    *,
    allow_draining: bool,
) -> PlayerClaims:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthError("Missing bearer token")
    settings = request.app.state.settings
    claims = decode_access_token(credentials.credentials, settings)
    is_draining = await PlayerTokenStore(request.app.state.redis_client).verify_player_access(
        app_id=claims.app_id,
        steam_id=claims.steam_id,
        jti=claims.jti,
        allow_draining=allow_draining,
    )
    return replace(claims, is_draining=is_draining) if is_draining else claims


async def get_current_player(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> PlayerClaims:
    return await _authenticate_player(request, credentials, allow_draining=False)


async def get_current_game_player(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> PlayerClaims:
    return await _authenticate_player(request, credentials, allow_draining=True)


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
CurrentGamePlayer = Annotated[PlayerClaims, Depends(get_current_game_player)]
CurrentAdmin = Annotated[AdminClaims, Depends(get_current_admin)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
