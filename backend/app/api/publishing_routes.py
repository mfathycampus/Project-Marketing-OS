import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import get_session
from app.models import Campaign, ContentItem, Project, Publication
from app.publishing import preflight, service

router = APIRouter()


class ScheduleIn(BaseModel):
    platform: str | None = None  # default: the item's own platform
    scheduled_at: datetime | None = None  # default: planned date at the default local time


class ScheduleAllIn(BaseModel):
    time: str | None = None  # "HH:MM" in the project's timezone


class MarkIn(BaseModel):
    url: str | None = None


def _pub(session: Session, pub_id: uuid.UUID) -> Publication:
    pub = session.get(Publication, pub_id)
    if pub is None:
        raise HTTPException(404, "publication not found")
    return pub


def _out(session: Session, p: Publication, ctx: dict | None = None) -> dict:
    item = session.get(ContentItem, p.content_item_id)
    campaign = session.get(Campaign, item.campaign_id)
    return {
        "id": p.id, "content_item_id": p.content_item_id, "project_id": p.project_id, "platform": p.platform,
        "provider": p.provider, "status": p.status, "scheduled_at": service._aware(p.scheduled_at),
        "published_at": service._aware(p.published_at) if p.published_at else None,
        "external_url": p.external_url, "attempts": p.attempts, "last_error": p.last_error,
        "headline": item.headline, "caption": service.caption_for(item, p.platform), "cta": item.cta, "campaign_name": campaign.name, "media_type": item.media_type, "has_video": item.has_video,
        "checks": preflight.check(session, item, p.platform, p.scheduled_at, ctx) if p.status == "scheduled" else None,
        "image": _image(item, p.platform),
    }


def _image(item: ContentItem, platform: str) -> dict:
    """The picture to post by hand: the layout drawn for this platform's feed (the same one automatic publishing
    sends), not the base design. Falls back to the base design when the platform layout is missing."""
    key = service.FEED_ASSET.get(platform, platform)
    shaped = (item.design or {}).get("platform_assets", {}).get(key)
    if not shaped:
        return {"url": f"/api/v1/content-items/{item.id}/design/image", "width": None, "height": None}
    return {"url": f"/api/v1/content-items/{item.id}/design/image?platform={key}",
            "width": shaped.get("width"), "height": shaped.get("height")}


@router.get("/content-items/{item_id}/preflight")
def item_preflight(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Will this post publish on each of its platforms? errors = it would fail; warnings = it goes out manually etc."""
    item = session.get(ContentItem, item_id)
    if item is None:
        raise HTTPException(404, "content item not found")
    return preflight.check_item(session, item)


@router.get("/publications/{pub_id}/attempts")
def publication_attempts(pub_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    from app.models import PublicationAttempt

    _pub(session, pub_id)
    rows = session.scalars(select(PublicationAttempt).where(PublicationAttempt.publication_id == pub_id)
                           .order_by(PublicationAttempt.attempt_no)).all()
    return [{"attempt": a.attempt_no, "status": a.status, "error": a.error,
             "started_at": service._aware(a.started_at), "finished_at": service._aware(a.finished_at) if a.finished_at else None,
             "external_url": a.external_url} for a in rows]


def _guard(fn, *args):
    try:
        return fn(*args)
    except service.PublishingError as exc:
        raise HTTPException(409, str(exc))


@router.post("/content-items/{item_id}/schedule", status_code=201)
def schedule_item(item_id: uuid.UUID, body: ScheduleIn, session: Session = Depends(get_session, scope="function")):
    item = session.get(ContentItem, item_id)
    if item is None:
        raise HTTPException(404, "content item not found")
    when = body.scheduled_at
    if when is None:
        if item.planned_date is None:
            raise HTTPException(422, "scheduled_at is required when the item has no planned date")
        project = session.get(Project, item.project_id)
        when = service.local_to_utc(item.planned_date, service.settings.publish_default_time, project.timezone)
    pub = _guard(service.schedule, session, item, when, body.platform)
    _guard(service.commit_or_conflict, session)
    return _out(session, pub)


@router.post("/projects/{project_id}/campaigns/{campaign_id}/schedule-all")
def schedule_campaign(project_id: uuid.UUID, campaign_id: uuid.UUID, body: ScheduleAllIn,
                      session: Session = Depends(get_session, scope="function")):
    c = session.get(Campaign, campaign_id)
    if c is None or c.project_id != project_id:
        raise HTTPException(404, "campaign not found")
    result = service.schedule_campaign(session, c, body.time)
    session.commit()
    return {"scheduled": result["scheduled"], "skipped": [{"id": str(x["id"]), "reason": x["reason"]} for x in result["skipped"]]}


@router.get("/projects/{project_id}/publications")
def list_publications(project_id: uuid.UUID, status: str | None = None, since: datetime | None = None,
                      until: datetime | None = None, limit: int = Query(default=2000, ge=1, le=5000),
                      session: Session = Depends(get_session, scope="function")):
    """since/until (scheduled_at) narrow the list for pages that need one period; without them, everything."""
    q = select(Publication).where(Publication.project_id == project_id).order_by(Publication.scheduled_at)
    if status:
        q = q.where(Publication.status == status)
    if since:
        q = q.where(Publication.scheduled_at >= since)
    if until:
        q = q.where(Publication.scheduled_at < until)
    pubs = session.scalars(q.limit(limit)).all()
    # one query for all items (with their platform variants) and one for their campaigns, instead of two per row;
    # _out's session.get() then finds them in the session instead of asking the database again
    item_ids = {p.content_item_id for p in pubs}
    ctx, keep = None, []
    if item_ids:
        items = session.scalars(select(ContentItem).where(ContentItem.id.in_(item_ids))
                                .options(selectinload(ContentItem.variants))).all()
        # held until the rows are built: the session's identity map is weak, so unreferenced rows can be dropped
        keep = session.scalars(select(Campaign).where(Campaign.id.in_({i.campaign_id for i in items}))).all()
        # the pre-flight lookups (design, video, connections) for every scheduled row at once
        ctx = preflight.prefetch(session, [i for i in items if i.id in {p.content_item_id for p in pubs
                                                                         if p.status == "scheduled"}])
    out = [_out(session, p, ctx) for p in pubs]
    del keep
    return out


@router.post("/publications/{pub_id}/cancel")
def cancel_publication(pub_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    pub = _guard(service.cancel, _pub(session, pub_id))
    session.commit()
    return _out(session, pub)


@router.post("/publications/{pub_id}/retry")
def retry_publication(pub_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    pub = _guard(service.retry, _pub(session, pub_id))
    _guard(service.commit_or_conflict, session)
    return _out(session, pub)


@router.post("/publications/{pub_id}/confirm-retry")
def confirm_retry_publication(pub_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    pub = _guard(service.confirm_retry, _pub(session, pub_id))
    _guard(service.commit_or_conflict, session)
    return _out(session, pub)


@router.post("/publications/{pub_id}/reschedule")
def reschedule_publication(pub_id: uuid.UUID, body: ScheduleIn, session: Session = Depends(get_session, scope="function")):
    if body.scheduled_at is None:
        raise HTTPException(422, "scheduled_at is required")
    pub = _guard(service.reschedule, _pub(session, pub_id), body.scheduled_at)
    _guard(service.commit_or_conflict, session)
    return _out(session, pub)


@router.post("/publications/{pub_id}/mark-published")
def mark_published(pub_id: uuid.UUID, body: MarkIn, session: Session = Depends(get_session, scope="function")):
    pub = _guard(service.mark_published, _pub(session, pub_id), body.url)
    _guard(service.commit_or_conflict, session)
    return _out(session, pub)
