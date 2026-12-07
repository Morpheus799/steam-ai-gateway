from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_JWT_SECRET = "dev-only-change-me-at-least-32-bytes-key"
DEFAULT_DEV_ADMIN_PASSWORD = "dev-admin-change-me"
DEFAULT_DEV_ADMIN_SESSION_SECRET = "dev-admin-session-secret-change-me-32b"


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
    steam_api_base_url: str = "https://partner.steam-api.com"
    steam_web_api_key: SecretStr = SecretStr("")
    steam_api_timeout_seconds: float = Field(default=5.0, gt=0)
    steam_allowed_app_ids: list[int] = Field(default_factory=list)
    auth_mock_mode: bool = False
    outbound_proxy: str | None = None
    plugins_dir: str = "plugins"
    plugin_runtime_dir: str = "data/.plugin_runtime"
    llm_mock_mode: bool = False
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_use_fake: bool = True
    rate_limit_rpm_default: int = Field(default=30, ge=1)
    rate_limit_tpm_default: int = Field(default=60000, ge=100)
    cooldown_strike_threshold: int = Field(default=5, ge=1)
    cooldown_duration_seconds: int = Field(default=300, ge=10)
    audit_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    max_images_per_request: int = Field(default=4, ge=1, le=16)
    max_image_bytes: int = Field(default=4 * 1024 * 1024, ge=1024)
    max_audios_per_request: int = Field(default=2, ge=1, le=8)
    max_audio_bytes: int = Field(default=8 * 1024 * 1024, ge=1024)
    admin_username: str = "admin"
    admin_password: SecretStr = SecretStr(DEFAULT_DEV_ADMIN_PASSWORD)
    admin_session_secret: SecretStr = SecretStr(DEFAULT_DEV_ADMIN_SESSION_SECRET)
    admin_jwt_expire_seconds: int = Field(default=3600, ge=60, le=86400)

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
            raise ValueError("Auth mock mode must be disabled in production.")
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
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
