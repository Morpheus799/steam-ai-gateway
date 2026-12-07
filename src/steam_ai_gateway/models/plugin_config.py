from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from steam_ai_gateway.db.base import Base, TimestampMixin


class PluginConfig(TimestampMixin, Base):
    __tablename__ = "plugin_configs"
    __table_args__ = (
        UniqueConstraint("app_id", "plugin_name", name="uq_plugin_configs_app_plugin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    app_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    plugin_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(32), default="0.1.0", nullable=False)
    author: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    max_input_chars: Mapped[int] = mapped_column(Integer, default=1024, nullable=False)
    max_llm_calls_per_request: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    plugin_settings: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    context_mode: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    max_history_turns: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    max_total_turns: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    session_idle_ttl_seconds: Mapped[int] = mapped_column(Integer, default=3600, nullable=False)
    session_max_lifetime_seconds: Mapped[int] = mapped_column(
        Integer, default=86400, nullable=False
    )
    max_concurrent_sessions: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    llm_bindings: Mapped[list["PluginLLMBinding"]] = relationship(
        back_populates="plugin_config",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    def __str__(self) -> str:
        return f"{self.app_id}:{self.plugin_name}"


class PluginLLMBinding(TimestampMixin, Base):
    __tablename__ = "plugin_llm_bindings"
    __table_args__ = (
        UniqueConstraint("plugin_config_id", "slot_name", name="uq_plugin_llm_bindings_slot"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    plugin_config_id: Mapped[int] = mapped_column(
        ForeignKey("plugin_configs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    slot_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_alias: Mapped[str] = mapped_column(String(128), index=True, default="", nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.7, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=512, nullable=False)
    response_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    rpm_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tpm_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_input_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    plugin_config: Mapped[PluginConfig] = relationship(back_populates="llm_bindings")
