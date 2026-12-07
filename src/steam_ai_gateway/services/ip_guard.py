import ipaddress
import logging
import time
from dataclasses import dataclass
from uuid import uuid4

from redis.asyncio import Redis
from starlette.requests import Request

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import RateLimitError

logger = logging.getLogger(__name__)

_ADMIN_FAIL_PREFIX = "gw:ipguard:admin_fail:"
_ADMIN_BAN_PREFIX = "gw:ipguard:admin_ban:"
_STEAM_RPM_PREFIX = "gw:ipguard:steam_rpm:"
_WINDOW_MS = 60_000
_WINDOW_TTL_SECONDS = 65


@dataclass(frozen=True, slots=True)
class LockedIpRecord:
    ip: str
    ttl_seconds: int
    reason: str


def _parse_valid_ip(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def _normalized_trusted_set(trusted_ips: list[str]) -> set[str]:
    result: set[str] = set()
    for item in trusted_ips:
        parsed = _parse_valid_ip(item)
        if parsed is not None:
            result.add(parsed)
    return result


def extract_client_ip(request: Request, settings: Settings) -> str:
    """提取真实客户端 IP：仅当直连对端属于可信代理列表时才采信转发头，防止伪造绕过。"""
    peer_raw = request.client.host if request.client else ""
    peer_ip = _parse_valid_ip(peer_raw)
    trusted = _normalized_trusted_set(settings.trusted_proxy_ips)

    if peer_ip is not None and peer_ip in trusted:
        cf_ip = _parse_valid_ip(request.headers.get("cf-connecting-ip"))
        if cf_ip is not None:
            return cf_ip

        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            # 从右向左寻找第一个不属于可信代理列表的 IP（防客户端左侧伪造）
            candidates = [_parse_valid_ip(part) for part in xff.split(",")]
            valid = [c for c in candidates if c is not None]
            for ip in reversed(valid):
                if ip not in trusted:
                    return ip
            if valid:
                return valid[-1]

    if peer_ip is not None:
        return peer_ip
    return peer_raw.strip() or "unknown"


class IpGuardService:
    """基于 Redis 的应用层 IP 失败锁定（管理员登录防爆破）与换票接口按 IP 限流服务。"""

    def __init__(self, redis_client: Redis, settings: Settings) -> None:
        self._redis = redis_client
        self._settings = settings

    @staticmethod
    def _admin_fail_key(ip: str) -> str:
        return f"{_ADMIN_FAIL_PREFIX}{ip}"

    @staticmethod
    def _admin_ban_key(ip: str) -> str:
        return f"{_ADMIN_BAN_PREFIX}{ip}"

    @staticmethod
    def _steam_rpm_key(ip: str) -> str:
        return f"{_STEAM_RPM_PREFIX}{ip}"

    async def get_admin_lockout_ttl(self, ip: str) -> int:
        ttl = int(await self._redis.ttl(self._admin_ban_key(ip)))
        return ttl if ttl > 0 else 0

    async def ensure_admin_login_allowed(self, ip: str) -> None:
        ttl = await self.get_admin_lockout_ttl(ip)
        if ttl > 0:
            raise RateLimitError(
                f"Too many failed admin login attempts; retry after {ttl} seconds",
                code="IP_LOCKED",
                retry_after=ttl,
            )

    async def record_admin_login_failure(self, ip: str) -> int:
        """记录一次管理员登录失败；达到阈值时锁定该 IP 并返回锁定秒数，否则返回 0。"""
        fail_key = self._admin_fail_key(ip)
        window = self._settings.admin_login_fail_window_seconds
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(fail_key)
            pipe.ttl(fail_key)
            results = await pipe.execute()
        failures = int(results[0])
        current_ttl = int(results[1])
        if failures == 1 or current_ttl < 0:
            await self._redis.expire(fail_key, window)

        if failures >= self._settings.admin_login_max_failures:
            lockout = self._settings.admin_login_lockout_seconds
            await self._redis.set(self._admin_ban_key(ip), "admin_login_failures", ex=lockout)
            await self._redis.delete(fail_key)
            logger.warning(
                "Admin login IP locked due to repeated failures",
                extra={"client_ip": ip, "failures": failures, "lockout_seconds": lockout},
            )
            return lockout
        return 0

    async def clear_admin_login_failures(self, ip: str) -> None:
        await self._redis.delete(self._admin_fail_key(ip))

    async def list_locked_admin_ips(self) -> list[LockedIpRecord]:
        records: list[LockedIpRecord] = []
        cursor = 0
        pattern = f"{_ADMIN_BAN_PREFIX}*"
        while True:
            cursor, keys = await self._redis.scan(cursor=cursor, match=pattern, count=100)
            for key in keys:
                key_str = key.decode("utf-8") if isinstance(key, bytes) else str(key)
                ip = key_str[len(_ADMIN_BAN_PREFIX) :]
                ttl = int(await self._redis.ttl(key_str))
                if ttl <= 0:
                    continue
                raw_reason = await self._redis.get(key_str)
                reason = (
                    raw_reason.decode("utf-8")
                    if isinstance(raw_reason, bytes)
                    else str(raw_reason or "admin_login_failures")
                )
                records.append(LockedIpRecord(ip=ip, ttl_seconds=ttl, reason=reason))
            if cursor == 0:
                break
        records.sort(key=lambda r: (-r.ttl_seconds, r.ip))
        return records

    async def unlock_admin_ip(self, ip: str) -> bool:
        deleted = int(await self._redis.delete(self._admin_ban_key(ip), self._admin_fail_key(ip)))
        return deleted > 0

    async def check_and_consume_steam_auth_rpm(self, ip: str) -> None:
        """对 /api/auth/steam 施加按客户端 IP 的 60 秒滑动窗口限流。"""
        limit = self._settings.auth_ip_rpm_limit
        key = self._steam_rpm_key(ip)
        now_ms = int(time.time() * 1000)
        window_start = now_ms - _WINDOW_MS

        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zcard(key)
            results = await pipe.execute()
        current_count = int(results[1])
        if current_count >= limit:
            oldest = await self._redis.zrange(key, 0, 0, withscores=True)
            retry_after = 60
            if oldest:
                oldest_ms = int(oldest[0][1])
                retry_after = max(1, int((oldest_ms + _WINDOW_MS - now_ms) / 1000) + 1)
            raise RateLimitError(
                "Too many authentication requests from this IP",
                code="IP_RATE_LIMITED",
                retry_after=retry_after,
            )

        member = f"{now_ms}:{uuid4().hex[:8]}"
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zadd(key, {member: float(now_ms)})
            pipe.expire(key, _WINDOW_TTL_SECONDS)
            await pipe.execute()
