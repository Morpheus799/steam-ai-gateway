from decimal import Decimal

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.models.player import Player
from steam_ai_gateway.models.provider import UsageLog


class UsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record_usage(
        self,
        *,
        request_id: str,
        player_id: int,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        slot_name: str,
        model_alias: str,
        channel_name: str | None,
        status: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: Decimal,
        latency_ms: int,
        ttft_ms: int | None = None,
    ) -> UsageLog:
        log = UsageLog(
            request_id=request_id,
            app_id=app_id,
            steam_id=steam_id,
            plugin_name=plugin_name,
            slot_name=slot_name,
            model_alias=model_alias,
            channel_name=channel_name,
            status=status,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            ttft_ms=ttft_ms,
        )
        self._session.add(log)

        if status == "success" or (
            status == "client_cancelled"
            and (cost_usd > 0 or prompt_tokens > 0 or completion_tokens > 0)
        ):
            stmt = (
                update(Player)
                .where(Player.id == player_id)
                .values(
                    total_requests=Player.total_requests + 1,
                    total_prompt_tokens=Player.total_prompt_tokens + prompt_tokens,
                    total_completion_tokens=Player.total_completion_tokens + completion_tokens,
                    total_cost_usd=Player.total_cost_usd + cost_usd,
                )
            )
            await self._session.execute(stmt)

        await self._session.commit()
        return log
