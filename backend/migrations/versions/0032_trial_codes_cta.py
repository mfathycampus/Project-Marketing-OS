"""Trial codes sent for a «تجربة» comment, and the standing call-to-action comment on older posts.

- comment_rules.code_server / code_key_enc / code_days: where a rule whose message has {code} gets a new code
  (the app's activation server and its admin token, encrypted), and the code's length in days
- social_comments.trial_code: the activation code issued for that comment (kept, so a retry sends the same one)
- publications.cta_comment_id / cta_commented_at: the page's own comment with the download link and the
  «اكتب تجربة» line, added to a post published before the line was part of every caption
- publications.comments_checked_at: when comments were last read, so older watched posts are read less often

Revision ID: 0032
Revises: 0031
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0032"
down_revision: Union[str, Sequence[str], None] = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("comment_rules", sa.Column("code_server", sa.String(300), nullable=False, server_default=""))
    op.add_column("comment_rules", sa.Column("code_key_enc", sa.Text(), nullable=True))
    op.add_column("comment_rules", sa.Column("code_days", sa.Integer(), nullable=False, server_default="7"))
    op.add_column("social_comments", sa.Column("trial_code", sa.String(60), nullable=True))
    op.add_column("publications", sa.Column("cta_comment_id", sa.String(200), nullable=True))
    op.add_column("publications", sa.Column("cta_commented_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("publications", sa.Column("comments_checked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("publications") as b:
        b.drop_column("comments_checked_at")
        b.drop_column("cta_commented_at")
        b.drop_column("cta_comment_id")
    with op.batch_alter_table("social_comments") as b:
        b.drop_column("trial_code")
    with op.batch_alter_table("comment_rules") as b:
        b.drop_column("code_days")
        b.drop_column("code_key_enc")
        b.drop_column("code_server")
