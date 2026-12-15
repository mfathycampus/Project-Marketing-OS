import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, IdMixin, TimestampMixin


class AutopilotSettings(Base, IdMixin, TimestampMixin):
    """Per-project autopilot: keep every day of the coming horizon covered by content, generated from what
    performed best. A person only approves; approval schedules the post automatically."""

    __tablename__ = "autopilot_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    posts_per_day: Mapped[int] = mapped_column(Integer, default=1)
    platforms: Mapped[list] = mapped_column(JSON, default=lambda: ["instagram", "facebook"])
    horizon_days: Mapped[int] = mapped_column(Integer, default=14)  # how far ahead content must exist
    batch_days: Mapped[int] = mapped_column(Integer, default=7)  # days covered by one generated campaign
    videos_per_week: Mapped[int] = mapped_column(Integer, default=1)
    # images vs videos (reels): "auto" follows the measured reach (video-led when reels reach far more people),
    # "video_first" = all videos but one image a week, "video_only", "fixed" = exactly videos_per_week
    media_mix: Mapped[str] = mapped_column(String(12), default="auto")
    post_times: Mapped[list] = mapped_column(JSON, default=list)  # ["19:00"]; empty = learn the best time
    review_lead_days: Mapped[int] = mapped_column(Integer, default=2)  # warn when a day this close is not approved
    guidance: Mapped[str] = mapped_column(Text, default="")  # standing instructions for every generated campaign
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(300), default="")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    notified_pending: Mapped[int] = mapped_column(Integer, default=0)  # pending count in the last approval notice
    # Performance brake: "auto" slows down / pauses generation when the results show nobody sees or engages with
    # the posts; "off" keeps the full cadence whatever the results (the diagnosis is still shown).
    brake: Mapped[str] = mapped_column(String(10), default="auto")
    health: Mapped[dict] = mapped_column(JSON, default=dict)  # the last diagnosis (app.insights.health.diagnose)
