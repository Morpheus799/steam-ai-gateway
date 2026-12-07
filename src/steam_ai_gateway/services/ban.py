from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.db.base import utc_now
from steam_ai_gateway.models.player import Player
from steam_ai_gateway.models.risk import PlayerBan
from steam_ai_gateway.repositories.player import PlayerRepository
from steam_ai_gateway.repositories.risk import PlayerBanRepository
from steam_ai_gateway.services.rate_limit import RateLimitService


class BanService:
    """玩家封禁与解封单源同步服务（同时更新数据库与 Redis 黑名单）。"""

    def __init__(
        self,
        *,
        session: AsyncSession,
        redis_client: Redis,
        settings: Settings,
    ) -> None:
        self._session = session
        self._player_repo = PlayerRepository(session)
        self._ban_repo = PlayerBanRepository(session)
        self._rate_limiter = RateLimitService(redis_client, settings)

    async def ban_player(
        self,
        *,
        app_id: int,
        steam_id: str,
        reason: str,
        ban_type: str = "permanent",
        duration_seconds: int | None = None,
        operator: str = "admin",
    ) -> PlayerBan:
        expire_at = (
            utc_now() + timedelta(seconds=duration_seconds)
            if duration_seconds is not None and duration_seconds > 0
            else None
        )
        if expire_at is None and ban_type == "temporary":
            ban_type = "permanent"

        player = await self._player_repo.get_by_app_and_steam(app_id, steam_id)
        if player is None:
            player = Player(
                app_id=app_id,
                steam_id=steam_id,
                is_active=(expire_at is not None),
            )
            self._session.add(player)
        elif expire_at is None:
            player.is_active = False

        ban = await self._ban_repo.create_ban(
            app_id=app_id,
            steam_id=steam_id,
            ban_type=ban_type,
            reason=reason,
            operator=operator,
            expire_at=expire_at,
        )
        await self._session.commit()

        await self._rate_limiter.add_to_blacklist(
            app_id,
            steam_id,
            reason=reason,
            ttl_seconds=duration_seconds,
        )
        return ban

    async def unban_player(self, *, app_id: int, steam_id: str) -> int:
        deactivated = await self._ban_repo.deactivate_active_bans(app_id, steam_id)
        player = await self._player_repo.get_by_app_and_steam(app_id, steam_id)
        if player is not None and not player.is_active:
            player.is_active = True
        await self._session.commit()
        await self._rate_limiter.remove_from_blacklist(app_id, steam_id)
        return deactivated
