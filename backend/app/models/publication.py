import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, IdMixin, TimestampMixin

# A content item has at most one live publication per platform; "failed" and "cancelled" are history.
ACTIVE_STATUSES = ("scheduled", "publishing", "needs_check", "awaiting_manual", "published")
_ACTIVE_SQL = "status IN (" + ", ".join(f"'{s}'" for s in ACTIVE_STATUSES) + ")"


class Publication(Base, IdMixin, TimestampMixin):
    """One content item published to one platform. Content state ends at APPROVED; this owns what comes after."""

    __tablename__ = "publications"
    __table_args__ = (  # the database, not a read-then-insert check, guarantees no double posting
        Index("uq_publications_active_item_platform", "content_item_id", "platform", unique=True,
              sqlite_where=text(_ACTIVE_SQL), postgresql_where=text(_ACTIVE_SQL)),
    )

    content_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("content_items.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    platform: Mapped[str] = mapped_column(String(30))
    provider: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="scheduled", index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    external_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # the page's own comment with the standing call to action, added to a post published before it was in captions
    cta_comment_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    cta_commented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comments_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PublicationAttempt(Base, IdMixin):
    __tablename__ = "publication_attempts"

    publication_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("publications.id"), index=True)
    attempt_no: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="started")
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    external_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    response: Mapped[dict] = mapped_column(JSON, default=dict)
