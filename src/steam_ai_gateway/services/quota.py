from decimal import ROUND_CEILING, Decimal

from redis.asyncio import Redis
from redis.exceptions import WatchError

from steam_ai_gateway.core.exceptions import ForbiddenError, GatewayError

MICRO_USD_SCALE = Decimal("1000000")
RESERVATION_TTL_SECONDS = 300
MAX_WATCH_RETRIES = 16


def usd_to_micro(amount: Decimal) -> int:
    if amount <= 0:
        return 0
    return int((amount * MICRO_USD_SCALE).to_integral_value(rounding=ROUND_CEILING))


class QuotaReservationService:
    """基于 Redis WATCH 乐观锁的并发费用额度预占与释放服务（单位：微美元）。"""

    def __init__(self, redis_client: Redis) -> None:
        self._redis = redis_client

    @staticmethod
    def _reserve_key(app_id: int, steam_id: str) -> str:
        return f"gw:quota_reserved:{app_id}:{steam_id}"

    async def get_reserved_micro(self, app_id: int, steam_id: str) -> int:
        raw = await self._redis.get(self._reserve_key(app_id, steam_id))
        return int(raw) if raw else 0

    async def reserve(
        self,
        *,
        app_id: int,
        steam_id: str,
        current_spent_usd: Decimal,
        quota_limit_usd: Decimal,
        reserve_usd: Decimal,
    ) -> int:
        key = self._reserve_key(app_id, steam_id)
        spent_micro = usd_to_micro(current_spent_usd)
        limit_micro = usd_to_micro(quota_limit_usd)
        reserve_micro = usd_to_micro(reserve_usd)

        for _ in range(MAX_WATCH_RETRIES):
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(key)
                    raw = await pipe.get(key)
                    current_reserved = int(raw) if raw else 0

                    if spent_micro + current_reserved >= limit_micro:
                        await pipe.unwatch()
                        raise ForbiddenError("Player quota limit exceeded")
                    if reserve_micro > 0 and (
                        spent_micro + current_reserved + reserve_micro > limit_micro
                    ):
                        await pipe.unwatch()
                        raise ForbiddenError("Player quota limit exceeded")

                    if reserve_micro == 0:
                        await pipe.unwatch()
                        return 0

                    new_reserved = current_reserved + reserve_micro
                    pipe.multi()
                    pipe.set(key, str(new_reserved), ex=RESERVATION_TTL_SECONDS)
                    await pipe.execute()
                    return reserve_micro
                except WatchError:
                    continue

        raise GatewayError(
            status_code=409,
            code="QUOTA_CONFLICT",
            message="Concurrent quota reservation conflict; please retry",
        )

    async def release(self, *, app_id: int, steam_id: str, reserved_micro: int) -> None:
        if reserved_micro <= 0:
            return
        key = self._reserve_key(app_id, steam_id)
        for _ in range(MAX_WATCH_RETRIES):
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(key)
                    raw = await pipe.get(key)
                    current_reserved = int(raw) if raw else 0
                    new_reserved = max(0, current_reserved - reserved_micro)
                    pipe.multi()
                    if new_reserved == 0:
                        pipe.delete(key)
                    else:
                        pipe.set(key, str(new_reserved), ex=RESERVATION_TTL_SECONDS)
                    await pipe.execute()
                    return
                except WatchError:
                    continue
