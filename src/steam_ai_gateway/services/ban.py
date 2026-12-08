from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.db.base import utc_now
from steam_ai_gateway.models.player import Player
from steam_ai_gateway.models.risk import PlayerBan
from steam_ai_gateway.repositories.player import PlayerRepository
from steam_ai_gateway.repositories.risk import PlayerBanRepository
from steam_ai_gateway.services.rate_limit import RateLimitService
from steam_ai_gateway.services.token_store import PlayerTokenStore


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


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
        self._token_store = PlayerTokenStore(redis_client)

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
        await self._token_store.revoke_active_jti(app_id=app_id, steam_id=steam_id)
        return ban

    async def unban_player(self, *, app_id: int, steam_id: str) -> int:
        deactivated = await self._ban_repo.deactivate_active_bans(app_id, steam_id)
        player = await self._player_repo.get_by_app_and_steam(app_id, steam_id)
        if player is not None and not player.is_active:
            player.is_active = True
        await self._session.commit()
        await self._rate_limiter.remove_from_blacklist(app_id, steam_id)
        return deactivated

    async def sync_player_ban_state(
        self,
        *,
        app_id: int,
        steam_id: str,
        player: Player | None = None,
    ) -> Player | None:
        """根据当前生效封禁记录同步玩家启用状态与 Redis 黑名单。"""
        now = utc_now()
        stmt = select(PlayerBan).where(
            PlayerBan.app_id == app_id,
            PlayerBan.steam_id == steam_id,
            PlayerBan.is_active.is_(True),
        )
        bans = list((await self._session.execute(stmt)).scalars().all())
        active_permanent: PlayerBan | None = None
        latest_temp: tuple[datetime, PlayerBan] | None = None

        for ban in bans:
            if ban.expire_at is None:
                active_permanent = ban
                break
            exp_utc = _as_utc(ban.expire_at)
            if exp_utc > now and (latest_temp is None or exp_utc > latest_temp[0]):
                latest_temp = (exp_utc, ban)

        target_player = (
            player
            if player is not None
            else await self._player_repo.get_by_app_and_steam(app_id, steam_id)
        )

        if active_permanent is not None:
            if target_player is not None and target_player.is_active:
                target_player.is_active = False
                await self._session.commit()
            await self._rate_limiter.add_to_blacklist(
                app_id,
                steam_id,
                reason=active_permanent.reason,
                ttl_seconds=None,
            )
            await self._token_store.revoke_active_jti(app_id=app_id, steam_id=steam_id)
            return target_player

        if target_player is not None and not target_player.is_active:
            target_player.is_active = True
            await self._session.commit()

        if latest_temp is not None:
            exp_utc, temp_ban = latest_temp
            ttl_seconds = max(1, int((exp_utc - now).total_seconds()))
            await self._rate_limiter.add_to_blacklist(
                app_id,
                steam_id,
                reason=temp_ban.reason,
                ttl_seconds=ttl_seconds,
            )
            await self._token_store.revoke_active_jti(app_id=app_id, steam_id=steam_id)
        else:
            await self._rate_limiter.remove_from_blacklist(app_id, steam_id)
        return target_player

    async def sync_player_active_state(self, *, player: Player, is_active: bool) -> Player:
        """同步玩家启用状态与 Redis 黑名单；重新启用时保留仍生效的封禁记录。"""
        if not is_active:
            player.is_active = False
            await self._session.commit()
            await self._rate_limiter.add_to_blacklist(
                player.app_id,
                player.steam_id,
                reason="disabled_by_admin",
                ttl_seconds=None,
            )
            await self._token_store.revoke_active_jti(
                app_id=player.app_id,
                steam_id=player.steam_id,
            )
            return player

        await self.sync_player_ban_state(
            app_id=player.app_id,
            steam_id=player.steam_id,
            player=player,
        )
        return player
