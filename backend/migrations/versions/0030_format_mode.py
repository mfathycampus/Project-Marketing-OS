"""Autopilot format mode (reels first).

Revision ID: 0030
Revises: 0029
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0030"
down_revision: Union[str, Sequence[str], None] = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("autopilot_settings", sa.Column("format_mode", sa.String(length=10), nullable=False, server_default="auto"))


def downgrade() -> None:
    with op.batch_alter_table("autopilot_settings") as b:
        b.drop_column("format_mode")
