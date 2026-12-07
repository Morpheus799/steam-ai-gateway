from datetime import UTC

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.db.base import utc_now
from steam_ai_gateway.models.player import Player
from steam_ai_gateway.models.risk import PlayerBan


class PlayerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_app_and_steam(self, app_id: int, steam_id: str) -> Player | None:
        stmt = select(Player).where(Player.app_id == app_id, Player.steam_id == steam_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_or_create_on_login(self, app_id: int, steam_id: str) -> Player:
        now = utc_now()
        player = await self.get_by_app_and_steam(app_id, steam_id)
        if player is not None:
            player.last_login_at = now
            await self._session.flush()
            return player

        new_player = Player(app_id=app_id, steam_id=steam_id, last_login_at=now)
        try:
            async with self._session.begin_nested():
                self._session.add(new_player)
                await self._session.flush()
            return new_player
        except IntegrityError:
            existing = await self.get_by_app_and_steam(app_id, steam_id)
            if existing is None:
                raise
            existing.last_login_at = now
            await self._session.flush()
            return existing

    async def has_active_ban(self, app_id: int, steam_id: str) -> bool:
        stmt = select(PlayerBan).where(
            PlayerBan.app_id == app_id,
            PlayerBan.steam_id == steam_id,
            PlayerBan.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        bans = result.scalars().all()
        now = utc_now()
        for ban in bans:
            if ban.expire_at is None:
                return True
            expire_at = (
                ban.expire_at
                if ban.expire_at.tzinfo is not None
                else ban.expire_at.replace(tzinfo=UTC)
            )
            if expire_at > now:
                return True
        return False
