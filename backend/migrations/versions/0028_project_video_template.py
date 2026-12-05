"""Add the project-level video composition template.

Revision ID: 0028
Revises: 0027
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0028"
down_revision: Union[str, Sequence[str], None] = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "brand_profiles",
        sa.Column("video_template", sa.String(length=40), nullable=False, server_default="classic"),
    )


def downgrade() -> None:
    op.drop_column("brand_profiles", "video_template")
