"""Limited API-key integration for Muse: read calendar/status, create drafts for approval.

No publish/approve endpoints exist here by design. Auth is X-API-Key whose
SHA-256 hex digest is configured as INTEGRATION_API_KEY_HASH (never the raw key).
"""
import hashlib
import hmac
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.content.state_machine import ContentStatus
from app.db import get_session
from app.models import Campaign, ContentItem, Project, Publication

router = APIRouter(prefix="/integration", tags=["integration"])


def require_api_key(x_api_key: str = Header(default="")) -> None:
    expected = (settings.integration_api_key_hash or "").strip().lower()
    if not expected:
        raise HTTPException(503, "integration API disabled")
    digest = hashlib.sha256(x_api_key.encode()).hexdigest()
    if not x_api_key or not hmac.compare_digest(digest, expected):
        raise HTTPException(401, "invalid API key")


def _project(session: Session, project_id: uuid.UUID) -> Project:
    p = session.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "project not found")
    return p


@router.get("/projects", dependencies=[Depends(require_api_key)])
def list_projects(session: Session = Depends(get_session, scope="function")):
    rows = session.scalars(select(Project).order_by(Project.created_at)).all()
    return [{"id": str(p.id), "name": p.name, "status": p.status} for p in rows]


@router.get("/projects/{project_id}/calendar", dependencies=[Depends(require_api_key)])
def calendar(project_id: uuid.UUID, date_from: date | None = None, date_to: date | None = None,
             session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    q = select(ContentItem).where(ContentItem.project_id == project_id)
    if date_from:
        q = q.where(ContentItem.planned_date >= date_from)
    if date_to:
        q = q.where(ContentItem.planned_date <= date_to)
    items = session.scalars(q.order_by(ContentItem.planned_date, ContentItem.created_at)).all()
    pubs = session.scalars(select(Publication).where(Publication.project_id == project_id)
                           .order_by(Publication.scheduled_at)).all()
    return {
        "items": [{"id": str(i.id), "platform": i.platform, "status": i.status,
                   "planned_date": i.planned_date.isoformat() if i.planned_date else None,
                   "planned_time": i.planned_time, "headline": i.headline,
                   "caption": i.caption, "media_type": i.media_type} for i in items],
        "publications": [{"id": str(p.id), "content_item_id": str(p.content_item_id),
                          "platform": p.platform, "status": p.status,
                          "scheduled_at": p.scheduled_at.isoformat(),
                          "external_url": p.external_url} for p in pubs],
    }


class DraftIn(BaseModel):
    platform: str = Field(min_length=1, max_length=30)
    headline: str = Field(default="", max_length=300)
    caption: str = Field(default="", max_length=5000)
    cta: str = Field(default="", max_length=200)
    planned_date: date | None = None
    planned_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    media_type: str = Field(default="image", pattern=r"^(image|video)$")


@router.post("/projects/{project_id}/drafts", status_code=201, dependencies=[Depends(require_api_key)])
def create_draft(project_id: uuid.UUID, body: DraftIn,
                 session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    campaign = session.scalar(select(Campaign).where(
        Campaign.project_id == project_id, Campaign.name == "Muse drafts"))
    if campaign is None:
        campaign = Campaign(project_id=project_id, name="Muse drafts",
                            objective="drafts for approval", source="manual")
        session.add(campaign)
        session.flush()
    item = ContentItem(project_id=project_id, campaign_id=campaign.id,
                       platform=body.platform, headline=body.headline, caption=body.caption,
                       cta=body.cta, planned_date=body.planned_date,
                       planned_time=body.planned_time, media_type=body.media_type,
                       status=ContentStatus.PENDING_APPROVAL.value)
    session.add(item)
    session.commit()
    return {"id": str(item.id), "status": item.status, "platform": item.platform}
