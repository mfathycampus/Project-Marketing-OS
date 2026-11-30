"""one live publication per content item and platform, enforced by the database

Two writers (an approval in the web process and the autopilot in the worker process) could each
see "no publication yet" and both insert one, so the same post went out twice. A partial unique
index closes that race. Duplicates that already exist are resolved first: the most advanced record
is kept and the others become "cancelled" with a note, so the upgrade never fails on old data.

Revision ID: 0025
Revises: 0024
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0025"
down_revision: Union[str, Sequence[str], None] = "0024"
branch_labels = None
depends_on = None

ACTIVE = ("scheduled", "publishing", "needs_check", "awaiting_manual", "published")
WHERE = "status IN (" + ", ".join(f"'{s}'" for s in ACTIVE) + ")"
# keep the record that went furthest: a published post beats one still waiting
RANK = {"published": 0, "publishing": 1, "needs_check": 2, "awaiting_manual": 3, "scheduled": 4}
NOTE = "duplicate publication record closed by migration 0025 (kept the most advanced one)"


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        f"SELECT id, content_item_id, platform, status, created_at FROM publications WHERE {WHERE}")).all()
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((str(r.content_item_id), r.platform), []).append(r)
    closed = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda r: (RANK.get(r.status, 9), str(r.created_at or "")))
        for r in group[1:]:
            # the note goes first; whatever the record said before is kept after it (nothing is lost)
            bind.execute(sa.text("UPDATE publications SET status = 'cancelled', last_error = CASE "
                                 "WHEN last_error IS NULL OR last_error = '' THEN :note "
                                 "ELSE :note || ' | before: ' || last_error END WHERE id = :id"),
                         {"note": NOTE, "id": r.id})
            closed += 1
    if closed:
        print(f"0025: closed {closed} duplicate publication record(s)")
    op.create_index("uq_publications_active_item_platform", "publications", ["content_item_id", "platform"],
                    unique=True, sqlite_where=sa.text(WHERE), postgresql_where=sa.text(WHERE))


def downgrade() -> None:
    op.drop_index("uq_publications_active_item_platform", table_name="publications")
