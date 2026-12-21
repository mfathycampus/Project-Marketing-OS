import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, IdMixin, TimestampMixin


class SocialConnection(Base, IdMixin, TimestampMixin):
    """A connected social account (Facebook Page or Instagram professional account) for a project."""

    __tablename__ = "social_connections"
    __table_args__ = (UniqueConstraint("project_id", "platform", name="uq_social_project_platform"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    platform: Mapped[str] = mapped_column(String(30))  # facebook | instagram | linkedin | youtube | tiktok
    account_id: Mapped[str] = mapped_column(String(100))
    account_name: Mapped[str] = mapped_column(String(200), default="")
    token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)  # YouTube/TikTok renewal
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | expired
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # the platform's message when it needed reconnecting
    comments_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # why comments could not be read/answered
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # LinkedIn tokens last ~60 days
    followers: Mapped[int | None] = mapped_column(Integer, nullable=True)  # page / account followers, fetched with results
    followers_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MetaPending(Base, IdMixin):
    """Accounts returned right after login (Meta Pages or LinkedIn organizations), waiting for the user to pick one. Tokens stay encrypted."""

    __tablename__ = "meta_pending"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    payload_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
