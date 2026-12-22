"""Maeen videos are produced in Muse's creator style by default.

Mohammed asked (2026-12-22) for the style of the reels Muse produced by hand
— the ones with the stronger reach — to become the template Marketing OS
renders Maeen videos with, instead of the current one. Point the Maeen
project's brand at the new "claude_creator" video template, and keep
video_voice="muse" alongside it (0037) so the voice does not regress.
The mandatory pinned/first comment is untouched.
"""
import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text(
        "UPDATE brand_profiles SET video_template = 'claude_creator', video_voice = 'muse' "
        "WHERE project_id IN "
        "(SELECT id FROM projects WHERE name LIKE '%معين%' OR lower(name) LIKE '%maeen%')"))


def downgrade():
    pass  # restoring the old template/voice would reintroduce what Mohammed replaced
