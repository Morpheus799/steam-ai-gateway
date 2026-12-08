import secrets

from redis.asyncio import Redis

from steam_ai_gateway.core.exceptions import AuthError, ForbiddenError, GatewayError
from steam_ai_gateway.services.rate_limit import RateLimitService

_STREAM_DRAIN_SAFETY_TTL_SECONDS = 600


def _decode_redis_str(raw: object) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw)


def _decode_redis_int(raw: object) -> int:
    text = _decode_redis_str(raw)
    if text is None:
        return 0
    try:
        return int(text)
    except ValueError:
        return 0


class PlayerTokenStore:
    """基于 Redis 的玩家单活 JWT 存储，支持换票时等待在途流式传输结束再失效旧令牌。"""

    def __init__(self, redis_client: Redis) -> None:
        self._redis = redis_client

    @staticmethod
    def active_key(app_id: int, steam_id: str) -> str:
        return f"gw:jwt:active:{app_id}:{steam_id}"

    @staticmethod
    def draining_key(app_id: int, steam_id: str) -> str:
        return f"gw:jwt:draining:{app_id}:{steam_id}"

    @staticmethod
    def streams_key(app_id: int, steam_id: str, jti: str) -> str:
        return f"gw:jwt:streams:{app_id}:{steam_id}:{jti}"

    async def set_active_jti(
        self,
        *,
        app_id: int,
        steam_id: str,
        jti: str,
        ttl_seconds: int,
    ) -> None:
        active_key = self.active_key(app_id, steam_id)
        draining_key = self.draining_key(app_id, steam_id)
        effective_ttl = max(1, ttl_seconds)
        drain_ttl = min(effective_ttl, _STREAM_DRAIN_SAFETY_TTL_SECONDS)

        existing_draining = _decode_redis_str(await self._redis.get(draining_key))
        if existing_draining:
            draining_streams = _decode_redis_int(
                await self._redis.get(self.streams_key(app_id, steam_id, existing_draining))
            )
            if draining_streams > 0:
                raise GatewayError(
                    status_code=409,
                    code="STREAM_REFRESH_LIMIT",
                    message=(
                        "Only one ticket exchange is allowed while a streaming request "
                        "is in progress"
                    ),
                )
            await self._redis.delete(draining_key)

        prev_jti = _decode_redis_str(await self._redis.get(active_key))
        if prev_jti and not secrets.compare_digest(prev_jti, jti):
            prev_streams = _decode_redis_int(
                await self._redis.get(self.streams_key(app_id, steam_id, prev_jti))
            )
            if prev_streams > 0:
                acquired = await self._redis.set(
                    draining_key,
                    prev_jti,
                    ex=drain_ttl,
                    nx=True,
                )
                if not acquired:
                    raise GatewayError(
                        status_code=409,
                        code="STREAM_REFRESH_LIMIT",
                        message=(
                            "Only one ticket exchange is allowed while a streaming request "
                            "is in progress"
                        ),
                    )
                await self._redis.set(active_key, jti, ex=effective_ttl)
                return

        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.set(active_key, jti, ex=effective_ttl)
            pipe.delete(draining_key)
            await pipe.execute()

    async def acquire_stream_slot(
        self,
        *,
        app_id: int,
        steam_id: str,
        jti: str,
        ttl_seconds: int,
    ) -> None:
        key = self.streams_key(app_id, steam_id, jti)
        safety_ttl = min(max(1, ttl_seconds), _STREAM_DRAIN_SAFETY_TTL_SECONDS)
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.incr(key)
            pipe.expire(key, safety_ttl)
            await pipe.execute()

    async def release_stream_slot(
        self,
        *,
        app_id: int,
        steam_id: str,
        jti: str,
    ) -> None:
        s_key = self.streams_key(app_id, steam_id, jti)
        remaining = int(await self._redis.decr(s_key))
        if remaining > 0:
            return

        await self._redis.delete(s_key)
        d_key = self.draining_key(app_id, steam_id)
        draining_jti = _decode_redis_str(await self._redis.get(d_key))
        if draining_jti is not None and secrets.compare_digest(draining_jti, jti):
            await self._redis.delete(d_key)

    async def revoke_active_jti(self, *, app_id: int, steam_id: str) -> None:
        await self._redis.delete(
            self.active_key(app_id, steam_id),
            self.draining_key(app_id, steam_id),
        )

    async def verify_player_access(
        self,
        *,
        app_id: int,
        steam_id: str,
        jti: str,
        allow_draining: bool = False,
    ) -> bool:
        """校验玩家黑名单与令牌有效性；返回 True 表示当前命中流式排空中的旧令牌。"""
        ban_key = RateLimitService.ban_key(app_id, steam_id)
        active_key = self.active_key(app_id, steam_id)
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.exists(ban_key)
            pipe.get(active_key)
            if allow_draining:
                pipe.get(self.draining_key(app_id, steam_id))
                pipe.get(self.streams_key(app_id, steam_id, jti))
            results = await pipe.execute()

        if bool(results[0]):
            raise ForbiddenError("Player is blacklisted")

        active_jti = _decode_redis_str(results[1])
        if active_jti is not None and secrets.compare_digest(active_jti, jti):
            return False

        if allow_draining:
            draining_jti = _decode_redis_str(results[2])
            draining_streams = _decode_redis_int(results[3])
            if (
                draining_jti is not None
                and draining_streams > 0
                and secrets.compare_digest(draining_jti, jti)
            ):
                return True

        raise AuthError("Access token has been superseded or revoked")
