"""Free-plan codes last 365 days: rules saved before the free plan still carry the old 7-day
trial length in code_days, so bring every free-tier rule to 365. Trial rules keep their length."""
import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text(
        "UPDATE comment_rules SET code_days = 365 WHERE code_tier = 'free' AND code_days <> 365"))


def downgrade():
    pass  # the old 7 was the bug; there is nothing to restore
