import hashlib
import time
from uuid import uuid4

from redis.asyncio import Redis

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import ForbiddenError, RateLimitError

WINDOW_MS = 60_000
WINDOW_TTL_SECONDS = 65
DUPLICATE_WINDOW_SECONDS = 30
DUPLICATE_REPEAT_THRESHOLD = 3


class RateLimitService:
    def __init__(self, redis_client: Redis, settings: Settings) -> None:
        self._redis = redis_client
        self._settings = settings

    @staticmethod
    def ban_key(app_id: int, steam_id: str) -> str:
        return f"gw:ban:{app_id}:{steam_id}"

    @staticmethod
    def _ban_key(app_id: int, steam_id: str) -> str:
        return RateLimitService.ban_key(app_id, steam_id)

    @staticmethod
    def _cooldown_key(app_id: int, steam_id: str) -> str:
        return f"gw:cooldown:{app_id}:{steam_id}"

    @staticmethod
    def _strikes_key(app_id: int, steam_id: str) -> str:
        return f"gw:strikes:{app_id}:{steam_id}"

    @staticmethod
    def _rpm_key(app_id: int, steam_id: str, scope: str | None = None) -> str:
        if scope:
            return f"gw:rpm:{app_id}:{steam_id}:{scope}"
        return f"gw:rpm:{app_id}:{steam_id}"

    @staticmethod
    def _tpm_key(app_id: int, steam_id: str, scope: str | None = None) -> str:
        if scope:
            return f"gw:tpm:{app_id}:{steam_id}:{scope}"
        return f"gw:tpm:{app_id}:{steam_id}"

    @staticmethod
    def _dup_key(app_id: int, steam_id: str, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        return f"gw:dup:{app_id}:{steam_id}:{digest}"

    async def is_blacklisted(self, app_id: int, steam_id: str) -> bool:
        return bool(await self._redis.exists(self._ban_key(app_id, steam_id)))

    async def add_to_blacklist(
        self,
        app_id: int,
        steam_id: str,
        *,
        reason: str = "banned",
        ttl_seconds: int | None = None,
    ) -> None:
        key = self._ban_key(app_id, steam_id)
        if ttl_seconds is not None and ttl_seconds > 0:
            await self._redis.set(key, reason, ex=ttl_seconds)
        else:
            await self._redis.set(key, reason)

    async def remove_from_blacklist(self, app_id: int, steam_id: str) -> None:
        await self._redis.delete(self._ban_key(app_id, steam_id))

    async def is_in_cooldown(self, app_id: int, steam_id: str) -> bool:
        return bool(await self._redis.exists(self._cooldown_key(app_id, steam_id)))

    async def _record_strike(self, app_id: int, steam_id: str) -> bool:
        key = self._strikes_key(app_id, steam_id)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, WINDOW_TTL_SECONDS)
            results = await pipe.execute()
        strikes = int(results[0])
        if strikes >= self._settings.cooldown_strike_threshold:
            await self._redis.set(
                self._cooldown_key(app_id, steam_id),
                "auto_cooldown",
                ex=self._settings.cooldown_duration_seconds,
            )
            await self._redis.delete(key)
            return True
        return False

    async def _check_and_consume_rpm_for_key(
        self,
        *,
        app_id: int,
        steam_id: str,
        key: str,
        limit: int,
        label: str,
    ) -> None:
        now_ms = int(time.time() * 1000)
        window_start = now_ms - WINDOW_MS
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zcard(key)
            results = await pipe.execute()
        current_count = int(results[1])
        if current_count >= limit:
            triggered = await self._record_strike(app_id, steam_id)
            if triggered:
                raise RateLimitError("Too many requests; temporary cooldown activated")
            raise RateLimitError(f"{label} RPM rate limit exceeded")

        member = f"{now_ms}:{uuid4().hex[:8]}"
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zadd(key, {member: float(now_ms)})
            pipe.expire(key, WINDOW_TTL_SECONDS)
            await pipe.execute()

    async def _check_tpm_for_key(
        self,
        *,
        app_id: int,
        steam_id: str,
        key: str,
        limit: int,
        label: str,
    ) -> None:
        now_ms = int(time.time() * 1000)
        window_start = now_ms - WINDOW_MS
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zrange(key, 0, -1)
            results = await pipe.execute()
        members: list[str] = results[1]
        total_tokens = 0
        for member in members:
            parts = member.split(":")
            if len(parts) >= 2 and parts[1].isdigit():
                total_tokens += int(parts[1])
        if total_tokens >= limit:
            triggered = await self._record_strike(app_id, steam_id)
            if triggered:
                raise RateLimitError("Token limit exceeded; temporary cooldown activated")
            raise RateLimitError(f"{label} TPM rate limit exceeded")

    async def _record_tpm_for_key(self, key: str, tokens: int) -> None:
        if tokens <= 0:
            return
        now_ms = int(time.time() * 1000)
        member = f"{now_ms}:{tokens}:{uuid4().hex[:8]}"
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zadd(key, {member: float(now_ms)})
            pipe.expire(key, WINDOW_TTL_SECONDS)
            await pipe.execute()

    async def check_and_consume_rpm(self, app_id: int, steam_id: str) -> None:
        await self._check_and_consume_rpm_for_key(
            app_id=app_id,
            steam_id=steam_id,
            key=self._rpm_key(app_id, steam_id),
            limit=self._settings.rate_limit_rpm_default,
            label="Global",
        )

    async def check_and_consume_slot_rpm(
        self,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        slot_name: str,
        limit: int,
    ) -> None:
        scope = f"{plugin_name}:{slot_name}"
        await self._check_and_consume_rpm_for_key(
            app_id=app_id,
            steam_id=steam_id,
            key=self._rpm_key(app_id, steam_id, scope=scope),
            limit=limit,
            label=f"Slot '{slot_name}'",
        )

    async def check_tpm(self, app_id: int, steam_id: str) -> None:
        await self._check_tpm_for_key(
            app_id=app_id,
            steam_id=steam_id,
            key=self._tpm_key(app_id, steam_id),
            limit=self._settings.rate_limit_tpm_default,
            label="Global",
        )

    async def check_slot_tpm(
        self,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        slot_name: str,
        limit: int,
    ) -> None:
        scope = f"{plugin_name}:{slot_name}"
        await self._check_tpm_for_key(
            app_id=app_id,
            steam_id=steam_id,
            key=self._tpm_key(app_id, steam_id, scope=scope),
            limit=limit,
            label=f"Slot '{slot_name}'",
        )

    async def record_tpm(self, app_id: int, steam_id: str, tokens: int) -> None:
        await self._record_tpm_for_key(self._tpm_key(app_id, steam_id), tokens)

    async def record_slot_tpm(
        self,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        slot_name: str,
        tokens: int,
    ) -> None:
        scope = f"{plugin_name}:{slot_name}"
        await self._record_tpm_for_key(self._tpm_key(app_id, steam_id, scope=scope), tokens)

    async def check_duplicate_input(self, app_id: int, steam_id: str, player_input: str) -> None:
        normalized = player_input.strip()
        if not normalized:
            return
        key = self._dup_key(app_id, steam_id, normalized)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, DUPLICATE_WINDOW_SECONDS)
            results = await pipe.execute()
        repeat_count = int(results[0])
        if repeat_count >= DUPLICATE_REPEAT_THRESHOLD:
            triggered = await self._record_strike(app_id, steam_id)
            if triggered:
                raise RateLimitError("Repeated input detected; temporary cooldown activated")

    async def check_request_allowed(self, app_id: int, steam_id: str) -> None:
        if await self.is_blacklisted(app_id, steam_id):
            raise ForbiddenError("Player is blacklisted")
        if await self.is_in_cooldown(app_id, steam_id):
            raise RateLimitError("Player is in temporary cooldown")
        await self.check_and_consume_rpm(app_id, steam_id)
        await self.check_tpm(app_id, steam_id)
