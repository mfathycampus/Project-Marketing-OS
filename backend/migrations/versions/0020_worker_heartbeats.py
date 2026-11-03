"""worker heartbeats shared between the web process and the worker process

Revision ID: 0020
Revises: 0019
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0020"
down_revision: Union[str, Sequence[str], None] = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "worker_heartbeats",
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("beat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("busy", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("stale_after", sa.Float(), nullable=False, server_default="120"),
        sa.Column("pid", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("host", sa.String(100), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_table("worker_heartbeats")
