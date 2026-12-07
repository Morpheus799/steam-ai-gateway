import json
import time
from typing import Any
from uuid import uuid4

from redis.asyncio import Redis

from steam_ai_gateway.core.exceptions import GatewayError
from steam_ai_gateway.plugins_core.contracts import ChatMessage

MAX_SESSION_BYTES = 65_536


class RedisSessionStore:
    """绑定单个 (app_id, steam_id, plugin_name) 作用域的受控 Redis 会话存储。"""

    def __init__(
        self,
        *,
        redis_client: Redis,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        max_history_turns: int,
        max_total_turns: int,
        idle_ttl_seconds: int,
        max_lifetime_seconds: int,
        max_concurrent_sessions: int,
    ) -> None:
        self._redis = redis_client
        self._app_id = app_id
        self._steam_id = steam_id
        self._plugin_name = plugin_name
        self._max_history_turns = max_history_turns
        self._max_total_turns = max_total_turns
        self._idle_ttl_seconds = idle_ttl_seconds
        self._max_lifetime_seconds = max_lifetime_seconds
        self._max_concurrent_sessions = max_concurrent_sessions

    def _session_key(self, session_id: str) -> str:
        return f"gw:sess:{self._app_id}:{self._steam_id}:{self._plugin_name}:{session_id}"

    def _active_set_key(self) -> str:
        return f"gw:active_sess:{self._app_id}:{self._steam_id}"

    def _member_name(self, session_id: str) -> str:
        return f"{self._plugin_name}:{session_id}"

    def _compute_ttl(self, created_at: int, now: int) -> int:
        remaining_lifetime = self._max_lifetime_seconds - (now - created_at)
        if remaining_lifetime <= 0:
            return 0
        return min(self._idle_ttl_seconds, remaining_lifetime)

    async def _prune_and_enforce_concurrency(self, incoming_session_id: str) -> None:
        active_key = self._active_set_key()
        incoming_member = self._member_name(incoming_session_id)
        members: list[str] = await self._redis.zrange(active_key, 0, -1)

        alive_members: list[str] = []
        stale_members: list[str] = []
        for member in members:
            if ":" not in member:
                stale_members.append(member)
                continue
            plugin_part, sess_part = member.split(":", 1)
            sess_key = f"gw:sess:{self._app_id}:{self._steam_id}:{plugin_part}:{sess_part}"
            if await self._redis.exists(sess_key):
                alive_members.append(member)
            else:
                stale_members.append(member)

        if stale_members:
            await self._redis.zrem(active_key, *stale_members)

        if incoming_member in alive_members:
            return

        overflow = len(alive_members) + 1 - self._max_concurrent_sessions
        if overflow > 0:
            evict_targets = alive_members[:overflow]
            for target in evict_targets:
                plugin_part, sess_part = target.split(":", 1)
                evict_key = f"gw:sess:{self._app_id}:{self._steam_id}:{plugin_part}:{sess_part}"
                await self._redis.delete(evict_key)
            await self._redis.zrem(active_key, *evict_targets)

    async def _load_raw(self, session_id: str) -> dict[str, Any] | None:
        raw = await self._redis.get(self._session_key(session_id))
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            await self.clear(session_id)
            return None
        if not isinstance(data, dict):
            await self.clear(session_id)
            return None

        now = int(time.time())
        created_at = int(data.get("created_at", now))
        if self._compute_ttl(created_at, now) <= 0:
            await self.clear(session_id)
            raise GatewayError(
                status_code=410,
                code="SESSION_EXPIRED",
                message="Session has reached max lifetime",
            )
        return data

    async def _save_raw(self, session_id: str, data: dict[str, Any]) -> None:
        now = int(time.time())
        created_at = int(data.get("created_at", now))
        ttl = self._compute_ttl(created_at, now)
        if ttl <= 0:
            await self.clear(session_id)
            raise GatewayError(
                status_code=410,
                code="SESSION_EXPIRED",
                message="Session has reached max lifetime",
            )

        messages: list[dict[str, str]] = data.get("messages", [])
        max_msgs = self._max_history_turns * 2
        if len(messages) > max_msgs:
            messages = messages[-max_msgs:]
            data["messages"] = messages

        encoded = json.dumps(data, ensure_ascii=False)
        while len(encoded.encode("utf-8")) > MAX_SESSION_BYTES and len(messages) > 1:
            messages = messages[1:]
            data["messages"] = messages
            encoded = json.dumps(data, ensure_ascii=False)

        if len(encoded.encode("utf-8")) > MAX_SESSION_BYTES:
            raise GatewayError(
                status_code=422,
                code="SESSION_TOO_LARGE",
                message="Session payload exceeds size limit",
            )

        await self._prune_and_enforce_concurrency(session_id)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.set(self._session_key(session_id), encoded, ex=ttl)
            pipe.zadd(self._active_set_key(), {self._member_name(session_id): float(now)})
            pipe.expire(self._active_set_key(), self._max_lifetime_seconds)
            await pipe.execute()

    async def create_session(self) -> str:
        session_id = uuid4().hex
        now = int(time.time())
        await self._save_raw(
            session_id,
            {"created_at": now, "total_turns": 0, "messages": []},
        )
        return session_id

    async def delete_session(self, session_id: str) -> bool:
        deleted = await self._redis.delete(self._session_key(session_id))
        await self._redis.zrem(self._active_set_key(), self._member_name(session_id))
        return bool(deleted)

    async def get_history(self, session_id: str) -> list[ChatMessage]:
        data = await self._load_raw(session_id)
        if data is None:
            return []
        result: list[ChatMessage] = []
        for item in data.get("messages", []):
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = item.get("content")
            if role in ("user", "assistant") and isinstance(content, str):
                result.append(ChatMessage(role=role, content=content))
        return result

    async def append_turn(self, session_id: str, user_text: str, assistant_text: str) -> None:
        now = int(time.time())
        data = await self._load_raw(session_id)
        if data is None:
            data = {"created_at": now, "total_turns": 0, "messages": []}

        total_turns = int(data.get("total_turns", 0))
        if total_turns >= self._max_total_turns:
            raise GatewayError(
                status_code=409,
                code="SESSION_TURN_LIMIT",
                message="Session has reached max total turns",
            )

        messages: list[dict[str, str]] = list(data.get("messages", []))
        messages.append({"role": "user", "content": user_text})
        messages.append({"role": "assistant", "content": assistant_text})
        data["messages"] = messages
        data["total_turns"] = total_turns + 1
        await self._save_raw(session_id, data)

    async def replace_history(self, session_id: str, messages: list[ChatMessage]) -> None:
        now = int(time.time())
        data = await self._load_raw(session_id)
        if data is None:
            data = {"created_at": now, "total_turns": 0, "messages": []}

        sanitized: list[dict[str, str]] = []
        for msg in messages:
            if msg.role not in ("user", "assistant"):
                raise GatewayError(
                    status_code=422,
                    code="INVALID_SESSION_ROLE",
                    message="Session history only permits 'user' or 'assistant' roles",
                )
            if not isinstance(msg.content, str):
                raise GatewayError(
                    status_code=422,
                    code="INVALID_SESSION_CONTENT",
                    message=(
                        "Session history only permits text messages; store media summaries instead"
                    ),
                )
            sanitized.append({"role": msg.role, "content": msg.content})

        data["messages"] = sanitized
        await self._save_raw(session_id, data)

    async def clear(self, session_id: str) -> None:
        await self.delete_session(session_id)
