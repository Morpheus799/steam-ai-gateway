import logging
import secrets
from typing import Any

from fastapi import FastAPI
from pydantic import SecretStr, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.core.config import DEFAULT_DEV_ADMIN_PASSWORD, Settings
from steam_ai_gateway.core.exceptions import AuthError, GatewayError
from steam_ai_gateway.core.security import hash_admin_password, verify_admin_password
from steam_ai_gateway.models.system_setting import SystemSetting

logger = logging.getLogger(__name__)

CREDENTIAL_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "admin_username",
        "admin_password_hash",
        "admin_credentials_version",
    }
)

EDITABLE_RUNTIME_KEYS: tuple[str, ...] = (
    "steam_api_base_url",
    "steam_web_api_key",
    "steam_api_timeout_seconds",
    "jwt_expire_seconds",
    "admin_jwt_expire_seconds",
    "rate_limit_rpm_default",
    "rate_limit_tpm_default",
    "cooldown_strike_threshold",
    "cooldown_duration_seconds",
    "audit_sample_rate",
    "max_images_per_request",
    "max_image_bytes",
    "max_audios_per_request",
    "max_audio_bytes",
    "admin_login_max_failures",
    "admin_login_fail_window_seconds",
    "admin_login_lockout_seconds",
    "auth_ip_rpm_limit",
)

EDITABLE_RUNTIME_KEY_SET: frozenset[str] = frozenset(EDITABLE_RUNTIME_KEYS)


def verify_current_admin_credentials(app: FastAPI, username: str, password: str) -> bool:
    settings: Settings = app.state.settings
    username_ok = secrets.compare_digest(username, settings.admin_username)
    password_hash: str | None = getattr(app.state, "admin_password_hash", None)
    if password_hash:
        password_ok = verify_admin_password(password, password_hash)
    else:
        password_ok = secrets.compare_digest(
            password,
            settings.admin_password.get_secret_value(),
        )
    return username_ok and password_ok


def _settings_to_raw_dict(settings: Settings) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for field_name in type(settings).model_fields:
        val = getattr(settings, field_name)
        if isinstance(val, SecretStr):
            raw[field_name] = val.get_secret_value()
        elif isinstance(val, list):
            raw[field_name] = list(val)
        else:
            raw[field_name] = val
    return raw


def _apply_validated_settings_in_place(target: Settings, validated: Settings) -> None:
    for field_name in EDITABLE_RUNTIME_KEYS:
        setattr(target, field_name, getattr(validated, field_name))
    target.admin_username = validated.admin_username


def _db_dialect_label(db_url: str) -> str:
    scheme = db_url.split("://", 1)[0] if "://" in db_url else db_url
    return scheme.split("+", 1)[0] or "unknown"


class RuntimeSettingsService:
    """持久化于 system_settings 表的运行时全局配置与管理员凭据覆盖服务。"""

    @staticmethod
    async def _fetch_all_map(session: AsyncSession) -> dict[str, Any]:
        stmt = select(SystemSetting)
        rows = list((await session.execute(stmt)).scalars().all())
        return {row.key: row.value for row in rows}

    @staticmethod
    async def _upsert_keys(session: AsyncSession, entries: dict[str, Any]) -> None:
        for key, value in entries.items():
            existing = await session.get(SystemSetting, key)
            if existing is None:
                session.add(SystemSetting(key=key, value=value))
            else:
                existing.value = value
        await session.commit()

    @classmethod
    async def load_and_apply(cls, app: FastAPI, session: AsyncSession) -> None:
        """启动时从 system_settings 加载覆盖值并应用至 app.state.settings。"""
        base_settings: Settings = getattr(app.state, "base_settings", app.state.settings)
        try:
            stored = await cls._fetch_all_map(session)
        except (OperationalError, ProgrammingError):
            logger.warning("system_settings table is unavailable; skipping runtime settings load")
            return

        candidate_raw = _settings_to_raw_dict(base_settings)
        for key in EDITABLE_RUNTIME_KEYS:
            if key in stored:
                candidate_raw[key] = stored[key]

        stored_username = stored.get("admin_username")
        if isinstance(stored_username, str) and stored_username.strip():
            candidate_raw["admin_username"] = stored_username.strip()

        try:
            validated = Settings.model_validate(candidate_raw)
        except ValidationError as exc:
            logger.error("Invalid persisted system_settings ignored on startup: %s", exc)
            return

        _apply_validated_settings_in_place(app.state.settings, validated)

        stored_hash = stored.get("admin_password_hash")
        app.state.admin_password_hash = (
            stored_hash if isinstance(stored_hash, str) and stored_hash else None
        )
        stored_cv = stored.get("admin_credentials_version")
        app.state.admin_credentials_version = (
            stored_cv if isinstance(stored_cv, int) and not isinstance(stored_cv, bool) else 0
        )

    @classmethod
    async def list_overridden_runtime_keys(cls, session: AsyncSession) -> list[str]:
        stored = await cls._fetch_all_map(session)
        return sorted(k for k in stored if k in EDITABLE_RUNTIME_KEY_SET)

    @classmethod
    async def update_runtime_settings(
        cls,
        app: FastAPI,
        session: AsyncSession,
        updates: dict[str, Any],
    ) -> list[str]:
        if not updates:
            return await cls.list_overridden_runtime_keys(session)

        invalid_keys = [k for k in updates if k not in EDITABLE_RUNTIME_KEY_SET]
        if invalid_keys:
            raise GatewayError(
                status_code=422,
                code="VALIDATION_ERROR",
                message=f"Unsupported setting keys: {', '.join(invalid_keys)}",
            )

        candidate_raw = _settings_to_raw_dict(app.state.settings)
        candidate_raw.update(updates)
        try:
            validated = Settings.model_validate(candidate_raw)
        except ValidationError as exc:
            errors = exc.errors()
            msg = errors[0].get("msg", "Invalid settings") if errors else "Invalid settings"
            raise GatewayError(status_code=422, code="VALIDATION_ERROR", message=msg) from exc

        to_persist: dict[str, Any] = {}
        for key in updates:
            val = getattr(validated, key)
            if isinstance(val, SecretStr):
                to_persist[key] = val.get_secret_value()
            elif isinstance(val, list):
                to_persist[key] = list(val)
            else:
                to_persist[key] = val

        await cls._upsert_keys(session, to_persist)
        _apply_validated_settings_in_place(app.state.settings, validated)
        return await cls.list_overridden_runtime_keys(session)

    @classmethod
    async def reset_runtime_settings(cls, app: FastAPI, session: AsyncSession) -> list[str]:
        """清除所有运行时参数覆盖并恢复 .env 默认值（保留管理员账号与密码覆盖）。"""
        stmt = delete(SystemSetting).where(SystemSetting.key.in_(EDITABLE_RUNTIME_KEYS))
        await session.execute(stmt)
        await session.commit()

        base_settings: Settings = getattr(app.state, "base_settings", app.state.settings)
        for key in EDITABLE_RUNTIME_KEYS:
            val = getattr(base_settings, key)
            if isinstance(val, list):
                setattr(app.state.settings, key, list(val))
            else:
                setattr(app.state.settings, key, val)

        return []

    @classmethod
    async def update_admin_credentials(
        cls,
        app: FastAPI,
        session: AsyncSession,
        *,
        current_password: str,
        new_username: str | None,
        new_password: str | None,
    ) -> tuple[str, int]:
        settings: Settings = app.state.settings
        if not verify_current_admin_credentials(app, settings.admin_username, current_password):
            raise AuthError("Current admin password is incorrect")

        cleaned_username = new_username.strip() if new_username is not None else None
        cleaned_password = new_password if new_password is not None else None

        if not cleaned_username and not cleaned_password:
            raise GatewayError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="Provide at least one of new_username or new_password",
            )

        if cleaned_password is not None:
            if len(cleaned_password) < 8:
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="New admin password must be at least 8 characters long",
                )
            if settings.app_env == "prod" and cleaned_password == DEFAULT_DEV_ADMIN_PASSWORD:
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="Default dev admin password is not allowed in production",
                )

        next_username = cleaned_username or settings.admin_username
        next_version = int(getattr(app.state, "admin_credentials_version", 0)) + 1
        to_persist: dict[str, Any] = {
            "admin_username": next_username,
            "admin_credentials_version": next_version,
        }
        next_hash: str | None = getattr(app.state, "admin_password_hash", None)
        if cleaned_password is not None:
            next_hash = hash_admin_password(cleaned_password)
            to_persist["admin_password_hash"] = next_hash

        await cls._upsert_keys(session, to_persist)
        settings.admin_username = next_username
        app.state.admin_password_hash = next_hash
        app.state.admin_credentials_version = next_version
        return next_username, next_version

    @staticmethod
    def build_readonly_info(settings: Settings) -> dict[str, Any]:
        return {
            "app_name": settings.app_name,
            "app_env": settings.app_env,
            "debug": settings.debug,
            "log_level": settings.log_level,
            "db_dialect": _db_dialect_label(settings.db_url),
            "redis_mode": "fakeredis" if settings.redis_use_fake else "redis",
            "auth_mock_mode": settings.auth_mock_mode,
            "llm_mock_mode": settings.llm_mock_mode,
            "plugins_dir": settings.plugins_dir,
            "ui_base_path": settings.ui_base_path,
            "sqladmin_base_path": settings.sqladmin_base_path,
            "outbound_proxy_configured": bool(settings.outbound_proxy),
            "trusted_proxy_ips": list(settings.trusted_proxy_ips),
        }
