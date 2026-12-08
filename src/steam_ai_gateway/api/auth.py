from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.api.deps import CurrentPlayer
from steam_ai_gateway.clients.steam import SteamClient
from steam_ai_gateway.db.session import get_db_session
from steam_ai_gateway.schemas.auth import CurrentPlayerResponse, SteamAuthRequest, SteamAuthResponse
from steam_ai_gateway.services.auth import AuthService
from steam_ai_gateway.services.ip_guard import IpGuardService, extract_client_ip

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/steam", response_model=SteamAuthResponse)
async def login_with_steam(
    payload: SteamAuthRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SteamAuthResponse:
    settings = request.app.state.settings
    client_ip = extract_client_ip(request, settings)
    await IpGuardService(
        request.app.state.redis_client,
        settings,
    ).check_and_consume_steam_auth_rpm(client_ip)

    steam_client = SteamClient(
        http_client=request.app.state.http_client,
        settings=settings,
    )
    service = AuthService(
        session=session,
        steam_client=steam_client,
        settings=settings,
        plugin_registry=request.app.state.plugin_registry,
        redis_client=request.app.state.redis_client,
    )
    return await service.login_with_steam(payload)


@router.get("/me", response_model=CurrentPlayerResponse)
async def get_me(
    current_player: CurrentPlayer,
) -> CurrentPlayerResponse:
    return CurrentPlayerResponse(
        steam_id=current_player.steam_id,
        app_id=current_player.app_id,
        issued_at=current_player.issued_at,
        expires_at=current_player.expires_at,
    )
