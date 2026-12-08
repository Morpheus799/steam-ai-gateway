from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.clients.steam import SteamClient
from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import ForbiddenError, GatewayError
from steam_ai_gateway.core.security import create_access_token
from steam_ai_gateway.plugins_core.registry import PluginRegistry
from steam_ai_gateway.repositories.player import PlayerRepository
from steam_ai_gateway.repositories.plugin import PluginConfigRepository
from steam_ai_gateway.schemas.auth import SteamAuthRequest, SteamAuthResponse
from steam_ai_gateway.services.token_store import PlayerTokenStore


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        steam_client: SteamClient,
        settings: Settings,
        plugin_registry: PluginRegistry,
        redis_client: Redis,
    ) -> None:
        self._session = session
        self._steam_client = steam_client
        self._settings = settings
        self._plugin_registry = plugin_registry
        self._token_store = PlayerTokenStore(redis_client)
        self._player_repo = PlayerRepository(session)
        self._plugin_repo = PluginConfigRepository(session)

    async def _validate_app_against_plugins(
        self,
        *,
        app_id: int,
        plugin_name: str | None,
    ) -> None:
        if plugin_name is not None:
            cleaned = plugin_name.strip()
            if not cleaned:
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="plugin_name must not be blank",
                )
            plugin = self._plugin_registry.get(cleaned)
            if app_id not in plugin.manifest.allowed_app_ids:
                raise ForbiddenError("AppID is not allowed for this plugin")
            config = await self._plugin_repo.get_by_app_and_name(app_id, cleaned)
            if config is None or not config.is_active:
                raise ForbiddenError("Plugin is not enabled for this app")
            return

        loaded_for_app = [
            manifest.name
            for manifest in self._plugin_registry.list_manifests()
            if app_id in manifest.allowed_app_ids
        ]
        if not loaded_for_app:
            raise ForbiddenError("AppID is not allowed by any loaded plugin")
        if not await self._plugin_repo.has_active_plugin_for_app(app_id, loaded_for_app):
            raise ForbiddenError("No active plugin is enabled for this AppID")

    async def login_with_steam(self, payload: SteamAuthRequest) -> SteamAuthResponse:
        await self._validate_app_against_plugins(
            app_id=payload.app_id,
            plugin_name=payload.plugin_name,
        )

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

        access_token, expires_in, token_jti = create_access_token(
            steam_id=steam_result.steam_id,
            app_id=payload.app_id,
            settings=self._settings,
        )
        await self._token_store.set_active_jti(
            app_id=payload.app_id,
            steam_id=steam_result.steam_id,
            jti=token_jti,
            ttl_seconds=expires_in,
        )
        return SteamAuthResponse(
            access_token=access_token,
            expires_in=expires_in,
            steam_id=steam_result.steam_id,
            app_id=payload.app_id,
        )
