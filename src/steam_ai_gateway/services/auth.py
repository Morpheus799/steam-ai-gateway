from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.clients.steam import SteamClient
from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import ForbiddenError
from steam_ai_gateway.core.security import create_access_token
from steam_ai_gateway.repositories.player import PlayerRepository
from steam_ai_gateway.schemas.auth import SteamAuthRequest, SteamAuthResponse


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        steam_client: SteamClient,
        settings: Settings,
    ) -> None:
        self._session = session
        self._steam_client = steam_client
        self._settings = settings
        self._player_repo = PlayerRepository(session)

    async def login_with_steam(self, payload: SteamAuthRequest) -> SteamAuthResponse:
        allowed_apps = self._settings.steam_allowed_app_ids
        if allowed_apps and payload.app_id not in allowed_apps:
            raise ForbiddenError("AppID is not allowed")

        steam_result = await self._steam_client.authenticate_ticket(
            app_id=payload.app_id,
            ticket=payload.ticket,
            identity=payload.identity,
        )

        player = await self._player_repo.get_or_create_on_login(
            app_id=payload.app_id,
            steam_id=steam_result.steam_id,
        )
        await self._session.commit()

        if not player.is_active or await self._player_repo.has_active_ban(
            app_id=payload.app_id,
            steam_id=steam_result.steam_id,
        ):
            raise ForbiddenError("Player is banned or disabled")

        access_token, expires_in = create_access_token(
            steam_id=steam_result.steam_id,
            app_id=payload.app_id,
            settings=self._settings,
        )
        return SteamAuthResponse(
            access_token=access_token,
            expires_in=expires_in,
            steam_id=steam_result.steam_id,
            app_id=payload.app_id,
        )
