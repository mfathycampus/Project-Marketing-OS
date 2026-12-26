"""Manual content: turn an existing media-library asset into a post, as-is.

The campaign path generates copy/design/video with AI; when the AI provider is
unavailable (or the finished file already exists, e.g. a ready-made Reel in the
media library) there was no way to create a content item from that asset, so
nothing could be approved or scheduled. This route closes that gap without any
AI generation and without re-processing the file: the VideoAsset/DesignAsset
rows point at the media file already on disk (``media/<id>/<file>``), the
caption/platforms/planned time come from the request, and the item lands in
``pending_approval`` so the existing approve -> schedule -> publish flow (and
its human approval) is reused unchanged.

A finished manual video carries its voice baked in, so it is stamped
``design.manual.finished``; the Muse-voice blocker honours that stamp instead
of demanding a separate voice-over file (see voice_studio.claude_voice_blocker).
"""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.schemas import CAPTION_LIMITS
from app.content.state_machine import ContentStatus
from app.db import get_session
from app.media.library import MediaLibrary, get_library
from app.models import (Campaign, ContentItem, ContentVariant, DesignAsset, DesignJob,
                        Project, VideoAsset)

router = APIRouter(tags=["manual-content"])

PLATFORMS = ("instagram", "facebook", "tiktok", "linkedin", "youtube", "x")
# CAPTION_LIMITS has no YouTube entry (campaigns never target it); a manual
# YouTube post is handed over for manual publishing, description limit 5000.
_LIMITS = {**CAPTION_LIMITS, "youtube": 5000}
_MIME = {".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/x-m4v",
         ".webm": "video/webm", ".mkv": "video/x-matroska",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp"}


class ManualContentIn(BaseModel):
    media_id: str = Field(min_length=1, max_length=64)
    caption: str = Field(min_length=1, max_length=5000)
    platforms: list[str] = Field(min_length=1, max_length=len(PLATFORMS))
    headline: str = Field(default="", max_length=300)
    cta: str = Field(default="", max_length=200)
    captions: dict[str, str] = Field(default_factory=dict)  # per-platform override
    planned_date: date | None = None
    planned_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    campaign_id: uuid.UUID | None = None

    @field_validator("platforms")
    @classmethod
    def _platforms(cls, value: list[str]) -> list[str]:
        out = list(dict.fromkeys(p.strip().lower() for p in value))
        bad = [p for p in out if p not in PLATFORMS]
        if bad:
            raise ValueError(f"منصة غير مدعومة: {', '.join(bad)} (المدعوم: {', '.join(PLATFORMS)})")
        return out

    @field_validator("caption")
    @classmethod
    def _caption(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("الكابشن مطلوب")
        return value.strip()


def _manual_campaign(session: Session, project_id: uuid.UUID) -> Campaign:
    campaign = session.scalar(select(Campaign).where(
        Campaign.project_id == project_id, Campaign.name == "محتوى يدوي"))
    if campaign is None:
        campaign = Campaign(project_id=project_id, name="محتوى يدوي",
                            objective="manual content from the media library", source="manual")
        session.add(campaign)
        session.flush()
    return campaign


@router.post("/projects/{project_id}/manual-content", status_code=201)
def create_manual_content(project_id: uuid.UUID, body: ManualContentIn,
                          lib: MediaLibrary = Depends(get_library),
                          session: Session = Depends(get_session, scope="function")):
    project = session.get(Project, project_id)
    if project is None or project.status == "deleted":
        raise HTTPException(404, "project not found")
    if body.planned_time and body.planned_date is None:
        raise HTTPException(422, "وقت الجدولة يحتاج تاريخًا أيضًا")
    try:
        meta = lib.get(body.media_id)
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc
    if meta.get("project_id") != str(project_id):
        raise HTTPException(404, "media not found")  # another project's asset: never leak across brands
    if meta.get("status") == "hold":
        raise HTTPException(422, "هذا الملف على الانتظار (hold): فعّله من مكتبة الوسائط أولًا")
    if meta.get("kind") not in ("video", "image"):
        raise HTTPException(422, "المحتوى اليدوي يحتاج فيديو أو صورة من المكتبة، لا ملف صوت")
    if not lib.file(body.media_id).is_file():
        raise HTTPException(422, "ملف الوسائط نفسه غير موجود على السيرفر")
    for platform in body.platforms:
        caption = (body.captions.get(platform) or body.caption).strip()
        if not caption:
            raise HTTPException(422, f"كابشن {platform} فارغ")
        if len(caption) > _LIMITS[platform]:
            raise HTTPException(422, f"كابشن {platform} أطول من الحد ({len(caption)} من {_LIMITS[platform]} حرفًا)")
    # a retried request must not create the same post twice
    for other in session.scalars(select(ContentItem).where(
            ContentItem.project_id == project_id,
            ContentItem.planned_date == body.planned_date,
            ContentItem.status.notin_((ContentStatus.ARCHIVED.value, ContentStatus.REJECTED.value)))):
        if ((other.design or {}).get("manual") or {}).get("media_id") == body.media_id:
            raise HTTPException(409, {"message": "يوجد منشور يدوي من هذا الملف في التاريخ نفسه",
                                      "content_item_id": str(other.id), "status": other.status})
    if body.campaign_id is not None:
        campaign = session.get(Campaign, body.campaign_id)
        if campaign is None or campaign.project_id != project_id:
            raise HTTPException(404, "campaign not found")
    else:
        campaign = _manual_campaign(session, project_id)

    kind = meta["kind"]
    storage_key = f"media/{meta['id']}/{meta['file']}"
    design = {"source": "manual",
              "manual": {"media_id": meta["id"], "finished": True, "voice": "baked-in"},
              "fields": {"image_media_id": meta["id"] if kind == "image" else ""}}
    if kind == "video":
        design["video_media"] = [meta["id"]]  # delete-protection reference, like generated posts
    item = ContentItem(project_id=project_id, campaign_id=campaign.id,
                       platform=body.platforms[0],
                       headline=(body.headline or meta.get("description") or meta.get("filename") or "")[:300],
                       caption=(body.captions.get(body.platforms[0]) or body.caption).strip(),
                       cta=body.cta, planned_date=body.planned_date, planned_time=body.planned_time,
                       media_type=kind, design=design,
                       status=ContentStatus.PENDING_APPROVAL.value)
    session.add(item)
    session.flush()
    for platform in body.platforms[1:]:
        session.add(ContentVariant(content_item_id=item.id, platform=platform,
                                   caption=(body.captions.get(platform) or body.caption).strip()))
    job = DesignJob(content_item_id=item.id, provider="manual", status="completed",
                    idempotency_key=f"manual-{item.id}")
    session.add(job)
    session.flush()
    width, height = meta.get("width") or 0, meta.get("height") or 0
    ext = "." + meta["file"].rsplit(".", 1)[-1].lower() if "." in meta["file"] else ""
    if kind == "video":
        session.add(VideoAsset(content_item_id=item.id, job_id=job.id, storage_key=storage_key,
                               mime_type=_MIME.get(ext, "video/mp4"), width=width, height=height,
                               duration_ms=meta.get("duration_ms") or 0))
        # the library poster is the cover: preflight/publishing require a DesignAsset,
        # and reusing the poster means no frame is re-rendered
        if lib.poster(meta["id"]).is_file():
            session.add(DesignAsset(content_item_id=item.id, job_id=job.id, provider="manual",
                                    template_key="manual-cover",
                                    storage_key=f"media/{meta['id']}/poster.jpg",
                                    mime_type="image/jpeg", width=width, height=height))
    else:
        session.add(DesignAsset(content_item_id=item.id, job_id=job.id, provider="manual",
                                template_key="manual", storage_key=storage_key,
                                mime_type=_MIME.get(ext, "image/png"), width=width, height=height))
    session.commit()

    from app.publishing import preflight
    from app.publishing.service import local_to_utc

    when = (local_to_utc(body.planned_date, body.planned_time or "19:00", project.timezone)
            if body.planned_date else None)
    return {"id": str(item.id), "campaign_id": str(campaign.id), "status": item.status,
            "media_id": meta["id"], "media_type": kind, "platforms": body.platforms,
            "planned_date": body.planned_date.isoformat() if body.planned_date else None,
            "planned_time": body.planned_time,
            "checks": [preflight.check(session, item, p, when) for p in body.platforms],
            "next": "pending_approval: اعتمد المنشور من صفحة الحملات ثم جدوله من صفحة النشر"}
