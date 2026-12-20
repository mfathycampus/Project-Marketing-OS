"""social_comments.code_issued_at: when a {code} rule issued its code (daily cap + audit)."""
import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("social_comments", sa.Column("code_issued_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table("social_comments") as b:
        b.drop_column("code_issued_at")
