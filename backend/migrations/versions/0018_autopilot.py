"""autopilot: per-project settings, campaign source/explanation, per-item posting time

Revision ID: 0018
Revises: 0017
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0018"
down_revision: Union[str, Sequence[str], None] = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "autopilot_settings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("posts_per_day", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("platforms", sa.JSON(), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("batch_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("videos_per_week", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("post_times", sa.JSON(), nullable=False),
        sa.Column("review_lead_days", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("guidance", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("notified_pending", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_autopilot_settings_project_id", "autopilot_settings", ["project_id"], unique=True)
    with op.batch_alter_table("campaigns") as b:
        b.add_column(sa.Column("source", sa.String(length=20), nullable=False, server_default="manual"))
        b.add_column(sa.Column("autopilot", sa.JSON(), nullable=True))
    with op.batch_alter_table("content_items") as b:
        b.add_column(sa.Column("planned_time", sa.String(length=5), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("content_items") as b:
        b.drop_column("planned_time")
    with op.batch_alter_table("campaigns") as b:
        b.drop_column("autopilot")
        b.drop_column("source")
    op.drop_index("ix_autopilot_settings_project_id", "autopilot_settings")
    op.drop_table("autopilot_settings")
