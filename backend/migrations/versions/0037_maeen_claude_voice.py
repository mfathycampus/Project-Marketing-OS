"""Maeen videos are produced in Muse's voice by default: set the Maeen project's
brand video_voice to "muse" so new autopilot videos wait for Muse's voiceover
(synthesized + attached automatically) instead of the automatic TTS voice."""
import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text(
        "UPDATE brand_profiles SET video_voice = 'muse' WHERE project_id IN "
        "(SELECT id FROM projects WHERE name LIKE '%معين%' OR lower(name) LIKE '%maeen%')"))


def downgrade():
    pass  # restoring the automatic voice would reintroduce the bug
