import json
import logging
from collections.abc import Sequence

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError

from steam_ai_gateway.clients.steam import (
    SteamClient,
    SteamPlayerProfile,
    build_default_steam_profile_url,
    is_mock_steam_id,
    is_valid_steam_id64,
)
from steam_ai_gateway.core.config import Settings

logger = logging.getLogger(__name__)

PROFILE_CACHE_HIT_TTL_SECONDS = 3600
PROFILE_CACHE_MISS_TTL_SECONDS = 300


class SteamProfileService:
    """批量解析并缓存真实 Steam 玩家的昵称、头像与个人主页链接（排除测试 SteamID）。"""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        redis_client: Redis,
        settings: Settings,
    ) -> None:
        self._steam_client = SteamClient(http_client=http_client, settings=settings)
        self._redis = redis_client
        self._settings = settings

    @staticmethod
    def _cache_key(steam_id: str) -> str:
        return f"gw:steam_profile:{steam_id}"

    def is_lookup_eligible(self, steam_id: str) -> bool:
        return not is_mock_steam_id(steam_id, self._settings) and is_valid_steam_id64(steam_id)

    async def resolve_profiles(
        self,
        steam_ids: Sequence[str],
        *,
        force_refresh: bool = False,
    ) -> dict[str, SteamPlayerProfile]:
        eligible = list(dict.fromkeys(sid for sid in steam_ids if self.is_lookup_eligible(sid)))
        if not eligible:
            return {}

        resolved: dict[str, SteamPlayerProfile] = {}
        missing: list[str] = []

        if force_refresh:
            missing = eligible
        else:
            cached_raw: list[str | bytes | None] | None = None
            try:
                cached_raw = await self._redis.mget([self._cache_key(sid) for sid in eligible])
            except RedisError as exc:
                logger.warning("Redis mget failed for Steam profile cache: %s", type(exc).__name__)

            if cached_raw is None:
                missing = eligible
            else:
                for sid, raw in zip(eligible, cached_raw, strict=True):
                    if raw is None:
                        missing.append(sid)
                        continue
                    try:
                        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
                        data = json.loads(text)
                    except (UnicodeDecodeError, ValueError):
                        missing.append(sid)
                        continue
                    if not isinstance(data, dict) or not isinstance(data.get("found"), bool):
                        missing.append(sid)
                        continue
                    if data["found"]:
                        resolved[sid] = SteamPlayerProfile(
                            steam_id=sid,
                            persona_name=data.get("persona_name"),
                            avatar_url=data.get("avatar_url"),
                            profile_url=data.get("profile_url")
                            or build_default_steam_profile_url(sid),
                        )

        if not missing:
            return resolved

        fetched = await self._steam_client.get_player_summaries(missing)
        if fetched is None:
            return resolved

        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                for sid in missing:
                    profile = fetched.get(sid)
                    if profile is not None:
                        payload = json.dumps(
                            {
                                "found": True,
                                "persona_name": profile.persona_name,
                                "avatar_url": profile.avatar_url,
                                "profile_url": profile.profile_url,
                            },
                            ensure_ascii=False,
                        )
                        pipe.set(self._cache_key(sid), payload, ex=PROFILE_CACHE_HIT_TTL_SECONDS)
                    else:
                        pipe.set(
                            self._cache_key(sid),
                            json.dumps({"found": False}),
                            ex=PROFILE_CACHE_MISS_TTL_SECONDS,
                        )
                await pipe.execute()
        except RedisError as exc:
            logger.warning(
                "Redis pipeline set failed for Steam profile cache: %s", type(exc).__name__
            )

        resolved.update(fetched)
        return resolved
