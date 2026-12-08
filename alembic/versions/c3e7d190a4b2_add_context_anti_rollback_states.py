"""add context_anti_rollback_states table

Revision ID: c3e7d190a4b2
Revises: 8a4c9f21e3b7
Create Date: 2026-12-08 11:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3e7d190a4b2"
down_revision: str | Sequence[str] | None = "8a4c9f21e3b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "context_anti_rollback_states",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("steam_id", sa.String(length=32), nullable=False),
        sa.Column("plugin_name", sa.String(length=64), nullable=False),
        sa.Column("slot_name", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("last_hash", sa.String(length=64), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "app_id",
            "steam_id",
            "plugin_name",
            "slot_name",
            "session_id",
            name="uq_context_anti_rollback_scope",
        ),
    )
    op.create_index(
        "ix_context_anti_rollback_states_app_id",
        "context_anti_rollback_states",
        ["app_id"],
    )
    op.create_index(
        "ix_context_anti_rollback_states_steam_id",
        "context_anti_rollback_states",
        ["steam_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_context_anti_rollback_states_steam_id",
        table_name="context_anti_rollback_states",
    )
    op.drop_index(
        "ix_context_anti_rollback_states_app_id",
        table_name="context_anti_rollback_states",
    )
    op.drop_table("context_anti_rollback_states")
