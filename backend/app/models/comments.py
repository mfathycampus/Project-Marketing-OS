import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, IdMixin, TimestampMixin


class SocialComment(Base, IdMixin, TimestampMixin):
    """A comment someone left on one of the project's published posts (Facebook or Instagram), and what was
    done with it: an answer drafted by the AI that waits for approval, a reply sent, or a private message sent
    because the comment had a keyword (a comment rule)."""

    __tablename__ = "social_comments"
    __table_args__ = (UniqueConstraint("platform", "external_id", name="uq_comment_platform_external"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    publication_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("publications.id"), nullable=True, index=True)
    platform: Mapped[str] = mapped_column(String(30))
    external_id: Mapped[str] = mapped_column(String(200))
    author_id: Mapped[str] = mapped_column(String(200), default="")
    author_name: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    commented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # new (waiting for a draft) | draft (an answer waits for approval) | sent | ignored | failed
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    kind: Mapped[str] = mapped_column(String(20), default="")  # question | praise | complaint | spam | other
    reply_text: Mapped[str] = mapped_column(Text, default="")
    reply_external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    handled_by: Mapped[str] = mapped_column(String(200), default="")  # "rule:<keyword>" | "ai" | "<username>"
    dm_status: Mapped[str] = mapped_column(String(20), default="")  # "" | sent | failed | skipped
    dm_rule_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    trial_code: Mapped[str | None] = mapped_column(String(60), nullable=True)  # issued for a rule with {code}
    code_issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # platforms with no private reply (YouTube/TikTok/LinkedIn): one-time claim link, hash only
    claim_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class CommentRule(Base, IdMixin, TimestampMixin):
    """"Write <keyword> in the comments and I'll send you ...": a comment with the keyword gets one private
    message (Meta's private reply: one per comment, within 7 days) and, optionally, a short public reply."""

    __tablename__ = "comment_rules"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    keyword: Mapped[str] = mapped_column(String(100))
    message: Mapped[str] = mapped_column(Text)  # the private message (e.g. the download link)
    public_reply: Mapped[str] = mapped_column(Text, default="")  # e.g. "بعتنالك رسالة خاصة 📩" ("" = none)
    content_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("content_items.id"), nullable=True)  # None = every post
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    # a message with {code} gets a new trial code per person from the app's activation server (app.trial_codes)
    code_server: Mapped[str] = mapped_column(String(300), default="")
    code_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)  # the server's admin token, encrypted
    code_days: Mapped[int] = mapped_column(Integer, default=365)
    code_tier: Mapped[str] = mapped_column(String(20), default="free")  # trial | free (the monthly free plan)
