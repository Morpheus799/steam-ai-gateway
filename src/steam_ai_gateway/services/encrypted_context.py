import base64
import hashlib
import hmac
import json
import os
import zlib
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.core.config import DEFAULT_DEV_CONTEXT_ENCRYPTION_KEY, Settings
from steam_ai_gateway.core.exceptions import GatewayError
from steam_ai_gateway.models.context_state import ContextAntiRollbackState
from steam_ai_gateway.plugins_core.contracts import ChatMessage

CONTEXT_TOKEN_VERSION = "v1"
_NONCE_BYTES = 12
_DEFAULT_SESSION_ID = "default"
_MAX_SESSION_ID_LEN = 64


def hash_context_blob(blob: str) -> str:
    return hashlib.sha256(blob.encode("ascii")).hexdigest()


def _derive_aes256_key(secret: str) -> bytes:
    raw = f"steam-ai-gateway:context:{CONTEXT_TOKEN_VERSION}:{secret}".encode()
    return hashlib.sha256(raw).digest()


def _normalize_session_id(session_id: str) -> str:
    cleaned = session_id.strip() if isinstance(session_id, str) else ""
    if not cleaned:
        return _DEFAULT_SESSION_ID
    if len(cleaned) > _MAX_SESSION_ID_LEN:
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message=f"session_id exceeds max length {_MAX_SESSION_ID_LEN}",
        )
    return cleaned


def _build_aad(
    *,
    app_id: int,
    steam_id: str,
    plugin_name: str,
    slot_name: str,
    session_id: str,
) -> bytes:
    return (
        f"{CONTEXT_TOKEN_VERSION}|{app_id}|{steam_id}|{plugin_name}|{slot_name}|{session_id}"
    ).encode()


def _parse_keyring(settings: Settings) -> tuple[str, dict[str, bytes]]:
    entries = settings.context_encryption_keys
    if not entries:
        if settings.app_env == "prod":
            raise GatewayError(
                status_code=500,
                code="CONTEXT_KEY_NOT_CONFIGURED",
                message=(
                    "CONTEXT_ENCRYPTION_KEYS must be configured in production "
                    "for encrypted_client slots"
                ),
            )
        return "dev", {"dev": _derive_aes256_key(DEFAULT_DEV_CONTEXT_ENCRYPTION_KEY)}

    keyring: dict[str, bytes] = {}
    primary_kid: str | None = None
    for idx, raw_entry in enumerate(entries, start=1):
        entry = raw_entry.strip()
        if not entry:
            continue
        if ":" in entry:
            kid, secret = entry.split(":", 1)
            kid = kid.strip()
            secret = secret.strip()
        else:
            kid = f"k{idx}"
            secret = entry
        if not kid or "." in kid or not secret:
            raise GatewayError(
                status_code=500,
                code="CONTEXT_KEY_INVALID",
                message="Invalid CONTEXT_ENCRYPTION_KEYS entry format; expected '<kid>:<secret>'",
            )
        if primary_kid is None:
            primary_kid = kid
        keyring[kid] = _derive_aes256_key(secret)

    if primary_kid is None or not keyring:
        raise GatewayError(
            status_code=500,
            code="CONTEXT_KEY_NOT_CONFIGURED",
            message="No usable keys found in CONTEXT_ENCRYPTION_KEYS",
        )
    return primary_kid, keyring


class ContextCipher:
    """使用 zlib + AES-256-GCM 对客户端托管上下文执行压缩认证加密与多密钥解密。"""

    def __init__(self, settings: Settings) -> None:
        self._primary_kid, self._keyring = _parse_keyring(settings)

    def seal(
        self,
        messages: list[dict[str, str]],
        *,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        slot_name: str,
        session_id: str,
        max_context_bytes: int,
        max_history_turns: int | None,
    ) -> str:
        trimmed = list(messages)
        if max_history_turns is not None and max_history_turns > 0:
            max_msgs = max_history_turns * 2
            if len(trimmed) > max_msgs:
                trimmed = trimmed[-max_msgs:]

        def _encode(items: list[dict[str, str]]) -> bytes:
            return json.dumps(
                {"v": 1, "sid": session_id, "m": items},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")

        raw_json = _encode(trimmed)
        while len(raw_json) > max_context_bytes and len(trimmed) > 1:
            trimmed = trimmed[1:]
            raw_json = _encode(trimmed)
        if len(raw_json) > max_context_bytes:
            raise GatewayError(
                status_code=422,
                code="CONTEXT_TOO_LARGE",
                message=f"Context payload exceeds max limit of {max_context_bytes} bytes",
            )

        compressed = zlib.compress(raw_json, level=6)
        nonce = os.urandom(_NONCE_BYTES)
        aad = _build_aad(
            app_id=app_id,
            steam_id=steam_id,
            plugin_name=plugin_name,
            slot_name=slot_name,
            session_id=session_id,
        )
        ciphertext = AESGCM(self._keyring[self._primary_kid]).encrypt(nonce, compressed, aad)
        encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{CONTEXT_TOKEN_VERSION}.{self._primary_kid}.{encoded}"

    def unseal(
        self,
        blob: str,
        *,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        slot_name: str,
        session_id: str,
        max_context_bytes: int,
    ) -> list[dict[str, str]]:
        max_token_chars = max(4096, max_context_bytes * 2 + 1024)
        if len(blob) > max_token_chars:
            raise GatewayError(
                status_code=422,
                code="CONTEXT_TOO_LARGE",
                message="Encrypted context token exceeds allowed size limit",
            )

        parts = blob.split(".", 2)
        if len(parts) != 3 or parts[0] != CONTEXT_TOKEN_VERSION:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Encrypted context token has invalid format",
            )
        _, kid, b64_payload = parts
        key = self._keyring.get(kid)
        if key is None:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Encrypted context key id is unknown or rotated out",
            )

        try:
            raw = base64.urlsafe_b64decode(b64_payload.encode("ascii"))
        except Exception as exc:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Encrypted context token is not valid base64",
            ) from exc

        if len(raw) <= _NONCE_BYTES + 16:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Encrypted context token is truncated",
            )

        nonce = raw[:_NONCE_BYTES]
        ciphertext = raw[_NONCE_BYTES:]
        aad = _build_aad(
            app_id=app_id,
            steam_id=steam_id,
            plugin_name=plugin_name,
            slot_name=slot_name,
            session_id=session_id,
        )
        try:
            compressed = AESGCM(key).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Encrypted context is invalid or has been tampered with",
            ) from exc

        try:
            decompressor = zlib.decompressobj()
            raw_json = decompressor.decompress(compressed, max_context_bytes + 1)
            trailing = decompressor.flush(1)
        except zlib.error as exc:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Encrypted context payload failed decompression",
            ) from exc

        if len(raw_json) > max_context_bytes or decompressor.unconsumed_tail or trailing:
            raise GatewayError(
                status_code=422,
                code="CONTEXT_TOO_LARGE",
                message=f"Decompressed context exceeds max limit of {max_context_bytes} bytes",
            )

        try:
            payload: Any = json.loads(raw_json.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Decrypted context JSON is malformed",
            ) from exc

        if (
            not isinstance(payload, dict)
            or payload.get("v") != 1
            or payload.get("sid") != session_id
            or not isinstance(payload.get("m"), list)
        ):
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_TOKEN",
                message="Decrypted context structure is invalid",
            )

        messages: list[dict[str, str]] = []
        for item in payload["m"]:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = item.get("content")
            if role in ("user", "assistant") and isinstance(content, str):
                messages.append({"role": role, "content": content})
        return messages


class EncryptedSessionStore:
    """单次请求内针对单个 encrypted_client 槽位的内存会话存储，兼容 SessionStoreProtocol。"""

    def __init__(
        self,
        *,
        db_session: AsyncSession,
        settings: Settings,
        app_id: int,
        steam_id: str,
        plugin_name: str,
        slot_name: str,
        incoming_blob: str | None,
        anti_rollback: bool,
        max_context_bytes: int,
        max_history_turns: int | None,
    ) -> None:
        self._db = db_session
        self._settings = settings
        self._app_id = app_id
        self._steam_id = steam_id
        self._plugin_name = plugin_name
        self._slot_name = slot_name
        self._incoming_blob = incoming_blob.strip() if isinstance(incoming_blob, str) else None
        if self._incoming_blob == "":
            self._incoming_blob = None
        self._anti_rollback = anti_rollback
        self._max_context_bytes = max(1024, max_context_bytes)
        self._max_history_turns = max_history_turns
        self._cipher: ContextCipher | None = None

        self._active_session_id: str | None = None
        self._loaded = False
        self._messages: list[dict[str, str]] = []
        self._mutated = False
        self._cleared = False
        self._incoming_hash: str | None = None
        self._rollback_row: ContextAntiRollbackState | None = None

    def _get_cipher(self) -> ContextCipher:
        if self._cipher is None:
            self._cipher = ContextCipher(self._settings)
        return self._cipher

    def _bind_session_id(self, raw_session_id: str) -> str:
        sid = _normalize_session_id(raw_session_id)
        if self._active_session_id is not None and self._active_session_id != sid:
            raise GatewayError(
                status_code=400,
                code="INVALID_CONTEXT_SESSION",
                message=(
                    f"Slot '{self._slot_name}' cannot switch session_id within a single request"
                ),
            )
        self._active_session_id = sid
        return sid

    async def _fetch_rollback_row(self, session_id: str) -> ContextAntiRollbackState | None:
        stmt = select(ContextAntiRollbackState).where(
            ContextAntiRollbackState.app_id == self._app_id,
            ContextAntiRollbackState.steam_id == self._steam_id,
            ContextAntiRollbackState.plugin_name == self._plugin_name,
            ContextAntiRollbackState.slot_name == self._slot_name,
            ContextAntiRollbackState.session_id == session_id,
        )
        return (await self._db.execute(stmt)).scalar_one_or_none()

    async def _ensure_loaded(self, raw_session_id: str) -> None:
        sid = self._bind_session_id(raw_session_id)
        if self._loaded:
            return

        if self._incoming_blob is not None:
            self._messages = self._get_cipher().unseal(
                self._incoming_blob,
                app_id=self._app_id,
                steam_id=self._steam_id,
                plugin_name=self._plugin_name,
                slot_name=self._slot_name,
                session_id=sid,
                max_context_bytes=self._max_context_bytes,
            )
            self._incoming_hash = hash_context_blob(self._incoming_blob)
        else:
            self._messages = []
            self._incoming_hash = None

        if self._anti_rollback:
            row = await self._fetch_rollback_row(sid)
            self._rollback_row = row
            if row is not None:
                if self._incoming_hash is None:
                    raise GatewayError(
                        status_code=409,
                        code="CONTEXT_ROLLBACK_DETECTED",
                        message="Missing encrypted context for an active anti-rollback session",
                    )
                matches_last = hmac.compare_digest(self._incoming_hash, row.last_hash)
                matches_prev = row.prev_hash is not None and hmac.compare_digest(
                    self._incoming_hash, row.prev_hash
                )
                if not (matches_last or matches_prev):
                    raise GatewayError(
                        status_code=409,
                        code="CONTEXT_ROLLBACK_DETECTED",
                        message="Uploaded encrypted context does not match the latest server hash",
                    )

        self._loaded = True

    async def get_history(self, session_id: str) -> list[ChatMessage]:
        await self._ensure_loaded(session_id)
        return [ChatMessage(role=m["role"], content=m["content"]) for m in self._messages]  # type: ignore[arg-type]

    async def append_turn(self, session_id: str, user_text: str, assistant_text: str) -> None:
        await self._ensure_loaded(session_id)
        self._messages.append({"role": "user", "content": user_text})
        self._messages.append({"role": "assistant", "content": assistant_text})
        if self._max_history_turns is not None and self._max_history_turns > 0:
            max_msgs = self._max_history_turns * 2
            if len(self._messages) > max_msgs:
                self._messages = self._messages[-max_msgs:]
        self._mutated = True
        self._cleared = False

    async def replace_history(self, session_id: str, messages: list[ChatMessage]) -> None:
        await self._ensure_loaded(session_id)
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
        self._messages = sanitized
        self._mutated = True
        self._cleared = False

    async def clear(self, session_id: str) -> None:
        self._bind_session_id(session_id)
        self._loaded = True
        self._messages = []
        self._mutated = True
        self._cleared = True

    async def finalize(self) -> tuple[bool, str | None]:
        """在请求成功结束后密封新密文，并在开启防回滚时持久化最新哈希。"""
        if not self._mutated or self._active_session_id is None:
            return False, None

        sid = self._active_session_id
        if self._cleared:
            if self._anti_rollback:
                await self._db.execute(
                    delete(ContextAntiRollbackState).where(
                        ContextAntiRollbackState.app_id == self._app_id,
                        ContextAntiRollbackState.steam_id == self._steam_id,
                        ContextAntiRollbackState.plugin_name == self._plugin_name,
                        ContextAntiRollbackState.slot_name == self._slot_name,
                        ContextAntiRollbackState.session_id == sid,
                    )
                )
                await self._db.commit()
            return True, None

        sealed = self._get_cipher().seal(
            self._messages,
            app_id=self._app_id,
            steam_id=self._steam_id,
            plugin_name=self._plugin_name,
            slot_name=self._slot_name,
            session_id=sid,
            max_context_bytes=self._max_context_bytes,
            max_history_turns=self._max_history_turns,
        )
        if self._anti_rollback:
            new_hash = hash_context_blob(sealed)
            row = self._rollback_row or await self._fetch_rollback_row(sid)
            if row is None:
                self._db.add(
                    ContextAntiRollbackState(
                        app_id=self._app_id,
                        steam_id=self._steam_id,
                        plugin_name=self._plugin_name,
                        slot_name=self._slot_name,
                        session_id=sid,
                        last_hash=new_hash,
                        prev_hash=None,
                        revision=1,
                    )
                )
            else:
                row.prev_hash = self._incoming_hash or row.last_hash
                row.last_hash = new_hash
                row.revision += 1
            await self._db.commit()

        return True, sealed
