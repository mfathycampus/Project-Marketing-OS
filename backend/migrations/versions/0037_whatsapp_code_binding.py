"""WhatsApp-bound free codes: rule flag, per-comment state, one-claim-per-number table.

down_revision is 0036 (PR #77, free-code 365 days): merge this after #77.
"""
import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("comment_rules",
                  sa.Column("require_whatsapp", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("social_comments",
                  sa.Column("whatsapp_status", sa.String(20), nullable=False, server_default=""))
    op.add_column("social_comments", sa.Column("whatsapp_hash", sa.String(64), nullable=True))
    op.add_column("social_comments", sa.Column("whatsapp_enc", sa.Text(), nullable=True))
    op.create_index("ix_social_comments_whatsapp_hash", "social_comments", ["whatsapp_hash"])
    op.create_table(
        "whatsapp_code_claims",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phone_hash", sa.String(64), nullable=False),
        sa.Column("comment_id", sa.Uuid(), sa.ForeignKey("social_comments.id"), nullable=True),
        sa.Column("code", sa.String(60), nullable=True),
        sa.UniqueConstraint("project_id", "phone_hash", name="uq_whatsapp_claim_project_phone"),
    )
    op.create_index("ix_whatsapp_code_claims_project_id", "whatsapp_code_claims", ["project_id"])


def downgrade():
    op.drop_table("whatsapp_code_claims")
    op.drop_index("ix_social_comments_whatsapp_hash", table_name="social_comments")
    with op.batch_alter_table("social_comments") as b:
        b.drop_column("whatsapp_enc")
        b.drop_column("whatsapp_hash")
        b.drop_column("whatsapp_status")
    with op.batch_alter_table("comment_rules") as b:
        b.drop_column("require_whatsapp")
