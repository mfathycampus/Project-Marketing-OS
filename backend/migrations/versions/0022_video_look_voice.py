"""brand video look defaults to the varied light looks; per-brand voice-over switch

Revision ID: 0022
Revises: 0021
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0022"
down_revision: Union[str, Sequence[str], None] = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("brand_profiles") as b:
        b.add_column(sa.Column("video_voice", sa.String(10), nullable=False, server_default="auto"))
    # the old default dark look ("modern") becomes the varied light looks; an explicit other choice is kept
    op.execute("UPDATE brand_profiles SET video_style = 'auto' WHERE video_style = 'modern'")


def downgrade() -> None:
    op.execute("UPDATE brand_profiles SET video_style = 'modern' WHERE video_style = 'auto'")
    with op.batch_alter_table("brand_profiles") as b:
        b.drop_column("video_voice")
