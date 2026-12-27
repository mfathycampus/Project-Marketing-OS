"""Limited API-key integration for Muse: read calendar/status, create drafts for approval.

No publish/approve endpoints exist here by design. Auth is X-API-Key whose
SHA-256 hex digest is configured as INTEGRATION_API_KEY_HASH (never the raw key).

Media drafts: Muse generates the voiceover/video itself and uploads it here;
the upload becomes a pending_approval draft only. A human approves it in
Marketing OS, and the system then schedules/publishes/measures as usual.
"""
import hashlib
import hmac
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.content.state_machine import ContentStatus
from app.db import get_session
from app.media.library import AUDIO_EXT, VIDEO_EXT, MediaError, get_library
from app.models import Campaign, ContentItem, DesignAsset, DesignJob, Project, Publication, VideoAsset

router = APIRouter(prefix="/integration", tags=["integration"])

# Stricter than the media library's 300 MB: Muse uploads short voiceovers/Reels.
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_VIDEO_BYTES = 100 * 1024 * 1024
PINNED_COMMENT = ("حمّل معين من هنا: https://getmaeen.com/ واكتب «تجربة» في تعليق "
                  "وأبعت لك كود النسخة التجريبية المجانية: 30 دقيقة معالجة بالذكاء الاصطناعي كل شهر.")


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


def _claude_campaign(session: Session, project_id: uuid.UUID) -> Campaign:
    campaign = session.scalar(select(Campaign).where(
        Campaign.project_id == project_id, Campaign.name == "Muse drafts"))
    if campaign is None:
        campaign = Campaign(project_id=project_id, name="Muse drafts",
                            objective="drafts for approval", source="manual")
        session.add(campaign)
        session.flush()
    return campaign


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
    campaign = _claude_campaign(session, project_id)
    item = ContentItem(project_id=project_id, campaign_id=campaign.id,
                       platform=body.platform, headline=body.headline, caption=body.caption,
                       cta=body.cta, planned_date=body.planned_date,
                       planned_time=body.planned_time, media_type=body.media_type,
                       status=ContentStatus.PENDING_APPROVAL.value)
    session.add(item)
    session.commit()
    return {"id": str(item.id), "status": item.status, "platform": item.platform}


class _LimitedReader:
    """Counts bytes while the library streams the upload to disk; stops past the cap."""

    def __init__(self, fileobj, limit: int):
        self._fileobj, self._limit, self._seen = fileobj, limit, 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._fileobj.read(size)
        self._seen += len(chunk)
        if self._seen > self._limit:
            raise MediaError(f"الملف أكبر من {self._limit // (1024 * 1024)} ميجابايت")
        return chunk


@router.post("/projects/{project_id}/media-drafts", status_code=201,
             dependencies=[Depends(require_api_key)])
def create_media_draft(project_id: uuid.UUID, file: UploadFile = File(...),
                       platform: str = Form(..., min_length=1, max_length=30),
                       headline: str = Form("", max_length=300),
                       caption: str = Form("", max_length=5000),
                       cta: str = Form("", max_length=200),
                       planned_date: date | None = Form(None),
                       planned_time: str | None = Form(None, pattern=r"^\d{2}:\d{2}$"),
                       session: Session = Depends(get_session, scope="function")):
    """Upload a Muse voiceover (audio) or finished video; creates a pending_approval draft.

    Audio becomes the draft's voiceover (design.voiceover, the same slot an uploaded
    voice uses) so the renderer builds the video with Muse's voice after approval.
    Video becomes a ready VideoAsset, publishable as-is once approved. Nothing here
    approves, schedules or publishes.
    """
    _project(session, project_id)
    ext = Path(file.filename or "").suffix.lower()
    if ext in AUDIO_EXT:
        kind, limit = "audio", MAX_AUDIO_BYTES
    elif ext in VIDEO_EXT:
        kind, limit = "video", MAX_VIDEO_BYTES
    else:
        raise HTTPException(422, "نوع الملف غير مدعوم: ارفع صوت (MP3/M4A/WAV) أو فيديو (MP4/MOV/WEBM)")
    if file.size is not None and file.size > limit:
        raise HTTPException(413, f"الملف أكبر من {limit // (1024 * 1024)} ميجابايت")
    lib = get_library()
    try:
        meta = lib.add_stream(file.filename or "", _LimitedReader(file.file, limit),
                              headline or caption[:300], project_id=str(project_id))
    except MediaError as exc:
        raise HTTPException(422, str(exc)) from exc
    if meta["kind"] != kind:  # extension lied about the content the library probed
        lib.delete(meta["id"])
        raise HTTPException(422, "محتوى الملف لا يطابق نوعه")
    storage_key = f"media/{meta['id']}/{meta['file']}"
    design = {"source": "muse", "media_id": meta["id"], "pinned_comment": PINNED_COMMENT}
    if kind == "audio":
        design["voiceover"] = {"key": storage_key, "media_id": meta["id"], "source": "muse"}
    else:
        design["video_media"] = [meta["id"]]
        # finished Muse video, voice baked in: without this stamp the Muse-voice
        # blocker refused approval/scheduling for want of a separate voice-over file
        design["manual"] = {"media_id": meta["id"], "finished": True, "voice": "baked-in"}
    campaign = _claude_campaign(session, project_id)
    item = ContentItem(project_id=project_id, campaign_id=campaign.id, platform=platform,
                       headline=headline, caption=caption, cta=cta, planned_date=planned_date,
                       planned_time=planned_time, media_type="video", design=design,
                       status=ContentStatus.PENDING_APPROVAL.value)
    session.add(item)
    session.flush()
    if kind == "video":
        job = DesignJob(content_item_id=item.id, provider="muse-upload", status="completed",
                        idempotency_key=f"muse-upload-{meta['id']}")
        session.add(job)
        session.flush()
        session.add(VideoAsset(content_item_id=item.id, job_id=job.id, storage_key=storage_key,
                               mime_type=file.content_type or "video/mp4",
                               width=meta.get("width") or 0, height=meta.get("height") or 0,
                               duration_ms=meta.get("duration_ms") or 0))
        if lib.poster(meta["id"]).is_file():  # cover from the library poster; preflight requires a DesignAsset
            session.add(DesignAsset(content_item_id=item.id, job_id=job.id, provider="muse-upload",
                                    template_key="manual-cover",
                                    storage_key=f"media/{meta['id']}/poster.jpg", mime_type="image/jpeg",
                                    width=meta.get("width") or 0, height=meta.get("height") or 0))
    session.commit()
    return {"id": str(item.id), "status": item.status, "platform": item.platform,
            "media_id": meta["id"], "kind": kind, "duration_ms": meta.get("duration_ms"),
            "pinned_comment": PINNED_COMMENT}


@router.get("/projects/{project_id}/voice-jobs", dependencies=[Depends(require_api_key)])
def voice_jobs(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Videos waiting for Muse's voice (brand video_voice="muse", no Muse voiceover yet),
    with the exact script to synthesize. Muse polls this, generates the audio in its own
    voice, and attaches it below — no manual upload, and nothing is approved/published."""
    _project(session, project_id)
    from app import voice_studio as vs

    if vs.voice_mode(session, project_id) != "muse":
        return {"voice_mode": vs.voice_mode(session, project_id), "jobs": []}
    items = session.scalars(select(ContentItem).where(
        ContentItem.project_id == project_id, ContentItem.media_type == "video",
        ContentItem.status.in_(("draft", "ai_generated", "design_ready", "pending_approval")))
        .order_by(ContentItem.planned_date.asc().nulls_last(), ContentItem.created_at)).all()
    jobs = [{"id": str(i.id), "status": i.status, "platform": i.platform, "headline": i.headline,
             "caption": i.caption, "cta": i.cta,
             "planned_date": i.planned_date.isoformat() if i.planned_date else None,
             "planned_time": i.planned_time, "lines": vs.lines_for(i),
             "script": " ".join(vs.lines_for(i))}
            for i in items if vs.needs_claude_voice(session, i)]
    return {"voice_mode": "muse", "jobs": jobs}


@router.post("/projects/{project_id}/content-items/{item_id}/voiceover",
             dependencies=[Depends(require_api_key)])
async def attach_claude_voiceover(project_id: uuid.UUID, item_id: uuid.UUID,
                                  file: UploadFile = File(...),
                                  session: Session = Depends(get_session, scope="function")):
    """Attach Muse's synthesized voiceover to an existing waiting video and re-render it.
    A pending_approval video returns to pending_approval; nothing is approved or published."""
    _project(session, project_id)
    item = session.get(ContentItem, item_id)
    if item is None or item.project_id != project_id:
        raise HTTPException(404, "content item not found")
    data = await file.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, f"الملف أكبر من {MAX_AUDIO_BYTES // (1024 * 1024)} ميجابايت")
    from app import voice_studio as vs

    try:
        vo = vs.save_voiceover(session, item, data, file.filename or "claude-voice.mp3", source="muse")
        vs.remake(session, item)
    except vs.VoiceError as exc:
        raise HTTPException(422, str(exc)) from exc
    session.refresh(item)
    return {"id": str(item.id), "status": item.status, "voiceover": vo,
            "pinned_comment": PINNED_COMMENT}
