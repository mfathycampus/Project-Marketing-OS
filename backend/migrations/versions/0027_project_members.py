"""project_members: which projects each non-admin user works on (more than one organisation on one server)

Nobody loses access on upgrade: every existing non-admin user becomes a member of every existing project, which is
exactly what they could see before. From then on an admin decides who works on what; a new project's creator is
added automatically.

Revision ID: 0027
Revises: 0026
"""
import uuid
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0027"
down_revision: Union[str, Sequence[str], None] = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_members",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
    )
    op.create_index("ix_project_members_project_id", "project_members", ["project_id"])
    op.create_index("ix_project_members_user_id", "project_members", ["user_id"])
    bind = op.get_bind()
    users = bind.execute(sa.text("SELECT id FROM users WHERE role != 'admin'")).scalars().all()
    projects = bind.execute(sa.text("SELECT id FROM projects WHERE status != 'deleted'")).scalars().all()
    table = sa.table("project_members", sa.column("id", sa.Uuid()), sa.column("project_id", sa.Uuid()),
                     sa.column("user_id", sa.Uuid()), sa.column("created_at", sa.DateTime(timezone=True)))
    now = datetime.now(timezone.utc)
    rows = [{"id": uuid.uuid4(), "project_id": _uuid(p), "user_id": _uuid(u), "created_at": now}
            for u in users for p in projects]
    if rows:
        op.bulk_insert(table, rows)


def _uuid(v):
    return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))


def downgrade() -> None:
    op.drop_index("ix_project_members_user_id", "project_members")
    op.drop_index("ix_project_members_project_id", "project_members")
    op.drop_table("project_members")
