"""drop plugin_configs.context_mode column

Revision ID: d4f8a2c19e03
Revises: c3e7d190a4b2
Create Date: 2026-12-08 15:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4f8a2c19e03"
down_revision: str | Sequence[str] | None = "c3e7d190a4b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("plugin_configs") as batch_op:
        batch_op.drop_column("context_mode")


def downgrade() -> None:
    with op.batch_alter_table("plugin_configs") as batch_op:
        batch_op.add_column(
            sa.Column(
                "context_mode",
                sa.String(length=32),
                nullable=False,
                server_default="none",
            )
        )
