"""Brand voice charter: the owner's fixed first-person voice, convictions and CTA rules.

Revision ID: 0031
Revises: 0030
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0031"
down_revision: Union[str, Sequence[str], None] = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("brand_profiles", sa.Column("voice_charter", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    with op.batch_alter_table("brand_profiles") as b:
        b.drop_column("voice_charter")
