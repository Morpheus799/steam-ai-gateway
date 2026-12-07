from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.models.risk import AuditLog, PlayerBan


class AuditLogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_log(
        self,
        *,
        request_id: str,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        event_type: str,
        matched_rule: str | None = None,
        player_input: str | None = None,
        model_output: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> AuditLog:
        log = AuditLog(
            request_id=request_id,
            app_id=app_id,
            steam_id=steam_id,
            plugin_name=plugin_name,
            event_type=event_type,
            matched_rule=matched_rule,
            player_input=player_input,
            model_output=model_output,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
        self._session.add(log)
        await self._session.commit()
        return log


class PlayerBanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_ban(
        self,
        *,
        app_id: int,
        steam_id: str,
        ban_type: str,
        reason: str,
        operator: str,
        expire_at: datetime | None,
    ) -> PlayerBan:
        ban = PlayerBan(
            app_id=app_id,
            steam_id=steam_id,
            ban_type=ban_type,
            reason=reason,
            operator=operator,
            expire_at=expire_at,
            is_active=True,
        )
        self._session.add(ban)
        await self._session.flush()
        return ban

    async def deactivate_active_bans(self, app_id: int, steam_id: str) -> int:
        stmt = (
            update(PlayerBan)
            .where(
                PlayerBan.app_id == app_id,
                PlayerBan.steam_id == steam_id,
                PlayerBan.is_active.is_(True),
            )
            .values(is_active=False)
        )
        result = await self._session.execute(stmt)
        return int(result.rowcount or 0)
