from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from steam_ai_gateway.db.base import Base, TimestampMixin


class ContextAntiRollbackState(TimestampMixin, Base):
    __tablename__ = "context_anti_rollback_states"
    __table_args__ = (
        UniqueConstraint(
            "app_id",
            "steam_id",
            "plugin_name",
            "slot_name",
            "session_id",
            name="uq_context_anti_rollback_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    app_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    steam_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    plugin_name: Mapped[str] = mapped_column(String(64), nullable=False)
    slot_name: Mapped[str] = mapped_column(String(64), nullable=False)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    last_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
