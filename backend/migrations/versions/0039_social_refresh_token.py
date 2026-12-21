"""Refresh tokens for YouTube/TikTok comment connections.

"""
import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("social_connections", sa.Column("refresh_token_enc", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("social_connections", "refresh_token_enc")
