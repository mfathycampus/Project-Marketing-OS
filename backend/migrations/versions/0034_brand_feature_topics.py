"""Brand feature topics: the product's features, one per post in turn, each with its own screens.

Revision ID: 0034
Revises: 0033
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0034"
down_revision: Union[str, Sequence[str], None] = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("brand_profiles", sa.Column("feature_topics", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("brand_profiles") as b:
        b.drop_column("feature_topics")
