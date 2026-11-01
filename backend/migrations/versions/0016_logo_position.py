"""add configurable brand logo position

Revision ID: 0016
Revises: 0015
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0016"
down_revision: Union[str, Sequence[str], None] = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("brand_profiles", sa.Column("logo_position", sa.String(length=20), nullable=False, server_default="top_right"))


def downgrade() -> None:
    op.drop_column("brand_profiles", "logo_position")
