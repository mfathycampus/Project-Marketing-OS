"""comments on published posts: AI-drafted replies waiting for approval, and keyword rules that send a private message

Revision ID: 0024
Revises: 0023
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0024"
down_revision: Union[str, Sequence[str], None] = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "social_comments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("publication_id", sa.Uuid(), sa.ForeignKey("publications.id"), nullable=True),
        sa.Column("platform", sa.String(30), nullable=False),
        sa.Column("external_id", sa.String(200), nullable=False),
        sa.Column("author_id", sa.String(200), nullable=False, server_default=""),
        sa.Column("author_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("commented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="new"),
        sa.Column("kind", sa.String(20), nullable=False, server_default=""),
        sa.Column("reply_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("reply_external_id", sa.String(200), nullable=True),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("handled_by", sa.String(200), nullable=False, server_default=""),
        sa.Column("dm_status", sa.String(20), nullable=False, server_default=""),
        sa.Column("dm_rule_id", sa.Uuid(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("platform", "external_id", name="uq_comment_platform_external"),
    )
    op.create_index("ix_social_comments_project_id", "social_comments", ["project_id"])
    op.create_index("ix_social_comments_publication_id", "social_comments", ["publication_id"])
    op.create_index("ix_social_comments_status", "social_comments", ["status"])
    op.create_table(
        "comment_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("keyword", sa.String(100), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("public_reply", sa.Text(), nullable=False, server_default=""),
        sa.Column("content_item_id", sa.Uuid(), sa.ForeignKey("content_items.id"), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sent_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_comment_rules_project_id", "comment_rules", ["project_id"])
    with op.batch_alter_table("social_connections") as b:
        b.add_column(sa.Column("comments_error", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("social_connections") as b:
        b.drop_column("comments_error")
    op.drop_table("comment_rules")
    op.drop_table("social_comments")
