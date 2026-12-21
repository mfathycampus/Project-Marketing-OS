"""One-time claim links for trial codes on YouTube/TikTok/LinkedIn (no private reply there).

"""
import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("social_comments", sa.Column("claim_token_hash", sa.String(64), nullable=True))
    op.add_column("social_comments", sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("social_comments", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_social_comments_claim_token_hash", "social_comments", ["claim_token_hash"])


def downgrade():
    op.drop_index("ix_social_comments_claim_token_hash", table_name="social_comments")
    op.drop_column("social_comments", "claimed_at")
    op.drop_column("social_comments", "claim_expires_at")
    op.drop_column("social_comments", "claim_token_hash")
