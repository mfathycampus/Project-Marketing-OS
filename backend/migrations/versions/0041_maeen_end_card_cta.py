"""Maeen video end card: current site and free-plan offer.

The 1 January 2027 video rendered with the new template still ended on the
old CTA stored on Maeen's brand profile: "جرّب مجانًا 7 أيام" and
Maeen.app (a different product). The 7-day trial was replaced by the free
plan, and Maeen's site is getmaeen.com. Fix the stored source so every
new render ends on the current CTA without manual editing.
"""
import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text(
        "UPDATE brand_profiles SET website = 'https://getmaeen.com/', "
        "offer = 'خطة مجانية: 30 دقيقة كل شهر' "
        "WHERE project_id IN "
        "(SELECT id FROM projects WHERE name LIKE '%معين%' OR lower(name) LIKE '%maeen%')"))


def downgrade():
    pass  # restoring the old trial wording/site would reintroduce a wrong CTA
