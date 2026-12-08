"""Performance brake and health on the autopilot; follower counts on social connections.

Revision ID: 0029
Revises: 0028
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0029"
down_revision: Union[str, Sequence[str], None] = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("autopilot_settings", sa.Column("brake", sa.String(length=10), nullable=False, server_default="auto"))
    op.add_column("autopilot_settings", sa.Column("health", sa.JSON(), nullable=True))
    op.add_column("social_connections", sa.Column("followers", sa.Integer(), nullable=True))
    op.add_column("social_connections", sa.Column("followers_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("social_connections") as b:
        b.drop_column("followers_at")
        b.drop_column("followers")
    with op.batch_alter_table("autopilot_settings") as b:
        b.drop_column("health")
        b.drop_column("brake")
