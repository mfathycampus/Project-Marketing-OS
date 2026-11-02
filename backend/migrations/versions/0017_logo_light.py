"""add a light (white) logo variant for dark backgrounds

Revision ID: 0017
Revises: 0016
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0017"
down_revision: Union[str, Sequence[str], None] = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("brand_profiles", sa.Column("logo_light_media_id", sa.String(length=40), nullable=True))


def downgrade() -> None:
    op.drop_column("brand_profiles", "logo_light_media_id")
