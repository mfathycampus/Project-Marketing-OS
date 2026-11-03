"""error events (grouped errors for the status page) and a monthly AI budget per project

Revision ID: 0021
Revises: 0020
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0021"
down_revision: Union[str, Sequence[str], None] = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "error_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("fingerprint", sa.String(40), nullable=False),
        sa.Column("source", sa.String(120), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("request_id", sa.String(40), nullable=False, server_default=""),
    )
    op.create_index("ix_error_events_fingerprint", "error_events", ["fingerprint"], unique=True)
    op.create_index("ix_error_events_last_at", "error_events", ["last_at"])
    with op.batch_alter_table("projects") as b:
        b.add_column(sa.Column("ai_budget_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("projects") as b:
        b.drop_column("ai_budget_usd")
    op.drop_table("error_events")
