from fakeredis.aioredis import FakeRedis
from redis.asyncio import Redis, from_url

from steam_ai_gateway.core.config import Settings


def build_redis_client(settings: Settings) -> Redis:
    if settings.redis_use_fake:
        return FakeRedis(decode_responses=True)
    return from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
    )
