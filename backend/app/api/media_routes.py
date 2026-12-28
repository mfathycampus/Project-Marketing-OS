import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.media.library import MediaError, MediaLibrary, clear_references, get_library, references
from app.models import Project

router = APIRouter(prefix="/media")


class BulkDelete(BaseModel):
    project_id: uuid.UUID
    expected_media_count: int = Field(ge=0)
    confirm: Literal["DELETE_PROJECT_MEDIA"]
    archive_content_name_contains: str | None = Field(default=None, min_length=2, max_length=80)
    expected_calendar_count: int | None = Field(default=None, ge=0)
    force_archive_all: bool = False


class MediaPatch(BaseModel):
    description: str | None = Field(default=None, max_length=300)
    feature: str | None = Field(default=None, max_length=80)  # "" clears the feature; omitted = keep
    status: Literal["active", "hold"] | None = None  # hold = kept in the library, never picked automatically
    focus: list[float] | None = Field(default=None, min_length=2, max_length=2)  # [x, y] in 0..1
    clear_focus: bool = False
    project_id: uuid.UUID | None = None  # move to this project (with move_project=true; null = unassigned)
    move_project: bool = False


def _project_id(session: Session, project_id: uuid.UUID | None) -> str | None:
    from app.security.projects import can_see, visible

    if project_id is None:
        if visible(session) is not None:  # unassigned media is the admins' to sort out
            raise HTTPException(422, "اختار المشروع")
        return None
    if not can_see(session, project_id):
        raise HTTPException(404, "project not found")
    p = session.get(Project, project_id)
    if p is None or p.status == "deleted":
        raise HTTPException(404, "project not found")
    return str(project_id)


@router.get("")
def list_media(project_id: uuid.UUID | None = None, unassigned: bool = False,
               feature: str | None = None, status: Literal["active", "hold"] | None = None,
               lib: MediaLibrary = Depends(get_library), session: Session = Depends(get_session, scope="function")):
    """One project's media (?project_id=...), the unassigned items (?unassigned=true), or everything;
    optionally only one ?feature=... and/or ?status=active|hold."""
    from app.security.projects import visible

    allowed = visible(session)
    if allowed is not None and project_id is None:  # not an admin: everything = the media of their projects
        return [] if unassigned else [m for m in lib.list(feature=feature, status=status)
                                       if m.get("project_id") in {str(a) for a in allowed}]
    return lib.list(project_id=_project_id(session, project_id), unassigned=unassigned,
                    feature=feature, status=status)


@router.post("", status_code=201)
def upload(file: UploadFile = File(...), description: str = Form(""), project_id: uuid.UUID | None = Form(None),
           feature: str = Form("", max_length=80), status: Literal["active", "hold"] = Form("active"),
           lib: MediaLibrary = Depends(get_library), session: Session = Depends(get_session, scope="function")):
    # sync on purpose: runs in the thread pool, and the upload is copied to disk in chunks (never read whole)
    pid = _project_id(session, project_id)
    try:
        return lib.add_stream(file.filename or "", file.file, description, project_id=pid, feature=feature, status=status)
    except MediaError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/bulk-delete")
def bulk_delete(body: BulkDelete, lib: MediaLibrary = Depends(get_library),
                session: Session = Depends(get_session, scope="function")):
    """Admin-only: delete every media item of ONE project, only when the caller confirms the exact
    counts it just read (a stale count deletes nothing). Optionally archive that project's calendar
    items whose headline contains a marker (e.g. "-v6"), cancelling their live publications first.
    Any reference from another project, or from a non-archived item outside the archive set, aborts."""
    import json

    from sqlalchemy import select

    from app.content import service as content_service
    from app.content.state_machine import ContentStatus
    from app.models import BrandProfile, ContentItem, DesignAsset, Publication, VideoAsset

    if body.force_archive_all:
        if body.archive_content_name_contains or body.expected_calendar_count is None:
            raise HTTPException(422, "force_archive_all يحتاج عدد التقويم المتوقع وبلا ماركر")
    elif bool(body.archive_content_name_contains) != (body.expected_calendar_count is not None):
        raise HTTPException(422, "ماركر التقويم وعدد عناصره المتوقع يُرسلان معًا")
    pid = _project_id(session, body.project_id)
    media = lib.list(project_id=pid)
    if len(media) != body.expected_media_count:
        raise HTTPException(409, f"عدد الوسائط تغيّر: المتوقع {body.expected_media_count} والحالي {len(media)}؛ لم يُحذف شيء")
    calendar: list[ContentItem] = []
    if body.force_archive_all or body.archive_content_name_contains:
        marker = (body.archive_content_name_contains or "").casefold()
        calendar = [it for it in session.scalars(select(ContentItem).where(
            ContentItem.project_id == body.project_id,
            ContentItem.status != ContentStatus.ARCHIVED.value))
            if body.force_archive_all or marker in (it.headline or "").casefold()]
        if len(calendar) != body.expected_calendar_count:
            raise HTTPException(409, f"عدد عناصر التقويم تغيّر: المتوقع {body.expected_calendar_count} "
                                     f"والحالي {len(calendar)}؛ لم يُحذف شيء")
    calendar_ids = {it.id for it in calendar}
    ids = {m["id"] for m in media}
    # every place a media id can hide: design JSON (image/video/voiceover/manual), asset storage
    # keys, brand logo/feature topics. Outside this project, or inside a live item we are not
    # archiving, any hit aborts before anything changes.
    for item in session.scalars(select(ContentItem)):
        if item.status == ContentStatus.ARCHIVED.value or item.id in calendar_ids:
            continue
        blob = json.dumps(item.design or {}, ensure_ascii=False)
        if any(mid in blob for mid in ids):
            raise HTTPException(409, "وسائط مستخدمة في منشور حي خارج مجموعة الأرشفة؛ لم يُحذف شيء")
    for model in (DesignAsset, VideoAsset):
        for asset, item in session.execute(select(model, ContentItem).join(
                ContentItem, ContentItem.id == model.content_item_id)):
            if any(asset.storage_key.startswith(f"media/{mid}/") for mid in ids) and \
                    item.status != ContentStatus.ARCHIVED.value and item.id not in calendar_ids:
                raise HTTPException(409, "وسائط مستخدمة في أصل منشور حي خارج مجموعة الأرشفة؛ لم يُحذف شيء")
    brands = list(session.scalars(select(BrandProfile)))
    for brand in brands:
        blob = json.dumps(brand.feature_topics or [], ensure_ascii=False)
        if str(brand.project_id) != pid and (brand.logo_media_id in ids or brand.logo_light_media_id in ids
                                             or any(mid in blob for mid in ids)):
            raise HTTPException(409, "وسائط مستخدمة في مشروع آخر؛ لم يُحذف شيء")
    if calendar and session.scalar(select(Publication.id).where(
            Publication.content_item_id.in_(calendar_ids), Publication.status == "publishing")):
        raise HTTPException(409, "نشر جارٍ الآن لعنصر من مجموعة الأرشفة؛ لم يُحذف شيء")
    cancelled = 0
    for pub in session.scalars(select(Publication).where(
            Publication.content_item_id.in_(calendar_ids) if calendar_ids else Publication.id.is_(None),
            Publication.project_id == body.project_id,
            Publication.status.in_(("scheduled", "awaiting_manual", "failed", "needs_check")))):
        pub.status = "cancelled"
        cancelled += 1
    # deterministic archive paths, never through APPROVED (no false approval in history)
    S = ContentStatus
    paths = {S.DRAFT: [S.ARCHIVED], S.AI_GENERATED: [S.DRAFT, S.ARCHIVED],
             S.DESIGN_PENDING: [S.AI_GENERATED, S.DRAFT, S.ARCHIVED],
             S.DESIGN_READY: [S.ARCHIVED], S.PENDING_APPROVAL: [S.DRAFT, S.ARCHIVED],
             S.APPROVED: [S.ARCHIVED], S.REJECTED: [S.ARCHIVED]}
    for item in calendar:
        for step in paths[S(item.status)]:
            content_service.move(session, item, step, note="bulk-delete cleanup")
    for model in (DesignAsset, VideoAsset):  # archived items lose assets pointing at deleted media
        for asset in session.scalars(select(model).where(model.content_item_id.in_(calendar_ids))):
            if any(asset.storage_key.startswith(f"media/{mid}/") for mid in ids):
                session.delete(asset)
    for brand in brands:
        if str(brand.project_id) == pid and brand.feature_topics:
            topics = []
            for topic in brand.feature_topics:
                topic = dict(topic or {})
                if isinstance(topic.get("media_ids"), list):
                    topic["media_ids"] = [x for x in topic["media_ids"] if x not in ids]
                topics.append(topic)
            brand.feature_topics = topics
    for m in media:
        clear_references(session, m["id"])
    session.commit()
    for m in media:
        lib.delete(m["id"])
    return {"deleted_media": len(media), "archived_calendar": len(calendar),
            "cancelled_publications": cancelled}


@router.patch("/{mid}")
def update(mid: str, body: MediaPatch, lib: MediaLibrary = Depends(get_library), session: Session = Depends(get_session, scope="function")):
    extra = {"project_id": _project_id(session, body.project_id)} if body.move_project else {}
    try:
        return lib.update(mid, body.description, body.focus, body.clear_focus, feature=body.feature, status=body.status, **extra)
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc
    except MediaError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/{mid}", status_code=204)
def delete(mid: str, force: bool = False, lib: MediaLibrary = Depends(get_library),
           session: Session = Depends(get_session, scope="function")):
    try:
        lib.get(mid)
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc
    refs = references(session, mid)
    if refs and not force:
        # still used by a logo or a post: block by default, let the caller confirm and force the unlink
        raise HTTPException(409, {
            "message": "هذه اللقطة مستخدمة في شعار مشروع أو منشور؛ أعد المحاولة بتأكيد الحذف لإزالتها من كل مكان.",
            "references": refs,
        })
    if refs:
        clear_references(session, mid)
        session.commit()
    lib.delete(mid)
    return Response(status_code=204)


@router.get("/{mid}/file")
def media_file(mid: str, lib: MediaLibrary = Depends(get_library)):
    try:
        return FileResponse(lib.file(mid))
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc


@router.get("/{mid}/poster")
def media_poster(mid: str, lib: MediaLibrary = Depends(get_library)):
    try:
        return FileResponse(lib.poster(mid), media_type="image/jpeg")
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc
