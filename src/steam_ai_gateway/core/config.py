import json
import re
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ADMIN_PREFIX_ALLOWED_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_RESERVED_TOP_SEGMENTS = frozenset({"api", "healthz"})

DEFAULT_DEV_JWT_SECRET = "dev-only-change-me-at-least-32-bytes-key"
DEFAULT_DEV_ADMIN_PASSWORD = "dev-admin-change-me"
DEFAULT_DEV_ADMIN_SESSION_SECRET = "dev-admin-session-secret-change-me-32b"
DEFAULT_DEV_CONTEXT_ENCRYPTION_KEY = "dev-only-context-encryption-key-change-me-32b"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    app_name: str = "steam-ai-gateway"
    app_env: Literal["dev", "test", "prod"] = "dev"
    debug: bool = False
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    db_url: str = "sqlite+aiosqlite:///./data/gateway.db"
    db_echo: bool = False
    jwt_secret_key: SecretStr = SecretStr(DEFAULT_DEV_JWT_SECRET)
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_expire_seconds: int = Field(default=1800, ge=60, le=86400)
    context_encryption_keys: Annotated[list[str], NoDecode] = Field(default_factory=list)
    default_max_context_bytes: int = Field(default=65_536, ge=1024)
    default_max_context_history_turns: int = Field(default=20, ge=1)
    steam_api_base_url: str = "https://partner.steam-api.com"
    steam_web_api_key: SecretStr = SecretStr("")
    steam_api_timeout_seconds: float = Field(default=5.0, gt=0)
    auth_mock_mode: bool = False
    auth_mock_allowed_steam_ids: Annotated[list[str], NoDecode] = Field(default_factory=list)
    outbound_proxy: str | None = None
    plugins_dir: str = "plugins"
    plugin_runtime_dir: str = "data/.plugin_runtime"
    webui_dist_dir: str = "web/dist"
    llm_mock_mode: bool = False
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_use_fake: bool = True
    rate_limit_rpm_default: int = Field(default=30, ge=1)
    rate_limit_tpm_default: int = Field(default=60000, ge=100)
    cooldown_strike_threshold: int = Field(default=5, ge=1)
    cooldown_duration_seconds: int = Field(default=300, ge=10)
    audit_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    max_images_per_request: int = Field(default=4, ge=1)
    max_image_bytes: int = Field(default=4 * 1024 * 1024, ge=1024)
    max_audios_per_request: int = Field(default=2, ge=1)
    max_audio_bytes: int = Field(default=8 * 1024 * 1024, ge=1024)
    admin_username: str = "admin"
    admin_password: SecretStr = SecretStr(DEFAULT_DEV_ADMIN_PASSWORD)
    admin_session_secret: SecretStr = SecretStr(DEFAULT_DEV_ADMIN_SESSION_SECRET)
    admin_jwt_expire_seconds: int = Field(default=3600, ge=60, le=86400)
    admin_path_prefix: str = ""
    trusted_proxy_ips: list[str] = Field(default_factory=lambda: ["127.0.0.1", "::1"])
    admin_login_max_failures: int = Field(default=5, ge=1, le=100)
    admin_login_fail_window_seconds: int = Field(default=300, ge=30, le=86400)
    admin_login_lockout_seconds: int = Field(default=900, ge=30, le=86400)
    auth_ip_rpm_limit: int = Field(default=60, ge=1, le=10000)

    @field_validator("auth_mock_allowed_steam_ids", "context_encryption_keys", mode="before")
    @classmethod
    def normalize_string_list_env(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("Expected a JSON list of strings")
                items = [str(item).strip() for item in parsed]
            else:
                items = [part.strip() for part in raw.split(",")]
            return [item for item in items if item]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("Expected a comma-separated string or list of strings")

    @field_validator("outbound_proxy", mode="before")
    @classmethod
    def normalize_blank_outbound_proxy(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("admin_path_prefix", mode="before")
    @classmethod
    def normalize_admin_path_prefix(cls, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("admin_path_prefix must be a string")
        cleaned = value.strip().strip("/")
        if not cleaned:
            return ""
        if not _ADMIN_PREFIX_ALLOWED_RE.fullmatch(cleaned) or "//" in cleaned:
            raise ValueError(
                "admin_path_prefix must contain only URL-safe path characters "
                "(A-Z, a-z, 0-9, ., _, -, /)"
            )
        segments = cleaned.split("/")
        if any(seg in ("", ".", "..") for seg in segments):
            raise ValueError("admin_path_prefix must not contain relative path segments")
        if segments[0].lower() in _RESERVED_TOP_SEGMENTS:
            raise ValueError(
                "admin_path_prefix must not start with reserved paths 'api' or 'healthz'"
            )
        return f"/{cleaned}"

    @property
    def ui_base_path(self) -> str:
        return f"{self.admin_path_prefix}/ui"

    @property
    def sqladmin_base_path(self) -> str:
        return f"{self.admin_path_prefix}/admin"

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if (
            len(self.jwt_secret_key.get_secret_value().encode("utf-8")) < 32
            and self.app_env == "prod"
        ):
            raise ValueError("JWT secret key must be at least 32 bytes long in production.")
        if (
            self.app_env == "prod"
            and self.jwt_secret_key.get_secret_value() == DEFAULT_DEV_JWT_SECRET
        ):
            raise ValueError("JWT secret key must be changed from the default in production.")
        if self.app_env == "prod" and self.auth_mock_mode:
            if not self.auth_mock_allowed_steam_ids:
                raise ValueError(
                    "Auth mock mode must be disabled in production unless "
                    "auth_mock_allowed_steam_ids is configured."
                )
            for allowed_id in self.auth_mock_allowed_steam_ids:
                if len(allowed_id) < 16 or len(allowed_id) > 32:
                    raise ValueError(
                        "Each auth_mock_allowed_steam_ids entry in production "
                        "must be 16 to 32 characters long."
                    )
        if self.app_env == "prod" and self.llm_mock_mode:
            raise ValueError("LLM mock mode must be disabled in production.")
        if self.app_env == "prod" and self.redis_use_fake:
            raise ValueError("Redis fake mode must be disabled in production.")
        if self.app_env == "prod":
            admin_pwd = self.admin_password.get_secret_value()
            if not admin_pwd or admin_pwd == DEFAULT_DEV_ADMIN_PASSWORD:
                raise ValueError("Admin password must be changed from the default in production.")
            admin_secret = self.admin_session_secret.get_secret_value()
            if len(admin_secret.encode("utf-8")) < 32:
                raise ValueError(
                    "Admin session secret must be at least 32 bytes long in production."
                )
            if admin_secret == DEFAULT_DEV_ADMIN_SESSION_SECRET:
                raise ValueError(
                    "Admin session secret must be changed from the default in production."
                )
            for entry in self.context_encryption_keys:
                secret = entry.split(":", 1)[1].strip() if ":" in entry else entry.strip()
                if len(secret.encode("utf-8")) < 32 or secret == DEFAULT_DEV_CONTEXT_ENCRYPTION_KEY:
                    raise ValueError(
                        "Each context_encryption_keys secret must be at least 32 bytes "
                        "and changed from the default in production."
                    )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
