"""Which kind of code a «تجربة» comment rule gives: a time-limited trial, or the app's free monthly plan.

Revision ID: 0033
Revises: 0032
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0033"
down_revision: Union[str, Sequence[str], None] = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("comment_rules", sa.Column("code_tier", sa.String(20), nullable=False, server_default="trial"))


def downgrade() -> None:
    with op.batch_alter_table("comment_rules") as b:
        b.drop_column("code_tier")
