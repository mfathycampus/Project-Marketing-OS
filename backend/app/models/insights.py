import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, IdMixin, TimestampMixin, utcnow


class PostMetric(Base, IdMixin, TimestampMixin):
    """Latest numbers of one published post: fetched from Meta, or typed in by hand for other platforms."""

    __tablename__ = "post_metrics"

    publication_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("publications.id"), unique=True, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # meta | manual
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reach: Mapped[int | None] = mapped_column(Integer, nullable=True)
    likes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    saves: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_watch_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    completion: Mapped[float | None] = mapped_column(Float, nullable=True)  # 0..1 share of viewers who watched to the end
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str] = mapped_column(String(300), default="")  # e.g. why some numbers are missing


class PostMetricSnapshot(Base, IdMixin, TimestampMixin):
    """One post's numbers frozen at a checkpoint (24h / 7d after publishing), so formats are judged
    at the same age. Captured at the first metrics fetch at/after the checkpoint, inside a grace
    window; a checkpoint missed by more than the window stays missing — never backfilled with
    today's numbers and called 24h."""

    __tablename__ = "post_metric_snapshots"
    __table_args__ = (UniqueConstraint("publication_id", "checkpoint", name="uq_snapshot_publication_checkpoint"),)

    publication_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("publications.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    checkpoint: Mapped[str] = mapped_column(String(10))  # h24 | d7
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reach: Mapped[int | None] = mapped_column(Integer, nullable=True)
    likes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    saves: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_watch_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    completion: Mapped[float | None] = mapped_column(Float, nullable=True)


class Lesson(Base, IdMixin, TimestampMixin):
    """What Claude learned from the results; the latest one is fed back into new campaigns / videos.
    project_id NULL = the video studio's lessons."""

    __tablename__ = "lessons"

    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), nullable=True, index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)  # {summary, do, avoid, winning_hooks}
    based_on: Mapped[int] = mapped_column(Integer, default=0)  # how many posts / videos it was drawn from
    ai_note: Mapped[str] = mapped_column(Text, default="")


class PerformanceAlert(Base, IdMixin, TimestampMixin):
    """Persisted alert emitted by the background performance monitor."""

    __tablename__ = "performance_alerts"
    __table_args__ = (UniqueConstraint("project_id", "fingerprint", name="uq_performance_alert_project_fingerprint"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(160))
    severity: Mapped[str] = mapped_column(String(20), default="medium")
    type: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rescheduled_count: Mapped[int] = mapped_column(Integer, default=0)
