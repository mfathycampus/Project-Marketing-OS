"""Home ("اليوم"): what needs the owner now, across every active project, in one request."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import ContentItem, Project, Publication

router = APIRouter()
ATTENTION = ("failed", "needs_check", "awaiting_manual")


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@router.get("/dashboard")
def dashboard(session: Session = Depends(get_session, scope="function")):
    from app import comments, voice_studio
    from app.autopilot.service import is_enabled

    from app.security.projects import visible

    now = datetime.now(timezone.utc)
    out = []
    allowed = visible(session)
    q = select(Project).where(Project.status == "active").order_by(Project.name)
    if allowed is not None:
        q = q.where(Project.id.in_(allowed))
    for p in session.scalars(q):
        tz = ZoneInfo(p.timezone or "Asia/Riyadh")
        start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        end = start + timedelta(days=1)
        pubs = select(Publication).where(Publication.project_id == p.id)
        count = lambda *w: session.scalar(select(func.count()).select_from(Publication).where(  # noqa: E731
            Publication.project_id == p.id, *w)) or 0
        nxt = session.scalars(pubs.where(Publication.status == "scheduled", Publication.scheduled_at >= now)
                              .order_by(Publication.scheduled_at).limit(1)).first()
        nxt_item = session.get(ContentItem, nxt.content_item_id) if nxt else None
        mode = voice_studio.voice_mode(session, p.id)
        voice = sum(1 for q in voice_studio.queue(session, p.id) if q["remaining"]) if mode == "mine" else 0
        out.append({
            "id": str(p.id), "name": p.name, "autopilot": is_enabled(session, p.id),
            "pending": session.scalar(select(func.count()).select_from(ContentItem).where(
                ContentItem.project_id == p.id, ContentItem.status == "pending_approval")) or 0,
            "voice_waiting": voice,
            "comments_waiting": comments.waiting_count(session, p.id),
            "today_scheduled": count(Publication.status == "scheduled", Publication.scheduled_at >= start,
                                     Publication.scheduled_at < end),
            "today_published": count(Publication.status == "published", Publication.published_at >= start,
                                     Publication.published_at < end),
            "attention": count(Publication.status.in_(ATTENTION)),
            "next": {"at": _aware(nxt.scheduled_at).isoformat(), "platform": nxt.platform,
                     "headline": nxt_item.headline if nxt_item else ""} if nxt else None,
        })
    totals = {k: sum(x[k] for x in out) for k in ("pending", "voice_waiting", "comments_waiting", "today_scheduled", "today_published",
                                                  "attention")}
    return {"projects": out, "totals": totals}
