"""Archive, restore and permanently delete a project.

Archive = pause: hidden from the list, the autopilot stops, future scheduled posts are cancelled (nothing is
published for an archived brand); every piece of data stays and the project can be restored.
Delete = everything the project owns, in the database and on disk (designs, videos, media, studio videos).
The audit log keeps its lines (who deleted what stays on record).
"""
import logging
import shutil
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (AIRun, AutopilotSettings, Campaign, CampaignJob, ContentItem, ContentStatusHistory,
                        ContentVariant, DesignAsset, DesignJob, Lesson, MetaPending, PerformanceAlert, PostMetric,
                        Project, Publication, PublicationAttempt, SocialConnection, VideoAsset, VoiceNote, SocialComment, CommentRule)

log = logging.getLogger("projects")


class ProjectError(ValueError):
    pass


def summary(session: Session, project_id: uuid.UUID) -> dict:
    """What a delete would remove (shown before asking to confirm)."""
    from app.media.library import get_library

    items = select(ContentItem.id).where(ContentItem.project_id == project_id)
    count = lambda q: len(session.scalars(q).all())  # noqa: E731
    return {
        "campaigns": count(select(Campaign.id).where(Campaign.project_id == project_id)),
        "content_items": count(items),
        "published": count(select(Publication.id).where(Publication.project_id == project_id,
                                                        Publication.status == "published")),
        "scheduled": count(select(Publication.id).where(Publication.project_id == project_id,
                                                        Publication.status == "scheduled")),
        "media": len(get_library().list(project_id=str(project_id))),
        "connections": count(select(SocialConnection.id).where(SocialConnection.project_id == project_id)),
    }


def archive(session: Session, project: Project) -> dict:
    cancelled = 0
    for pub in session.scalars(select(Publication).where(Publication.project_id == project.id,
                                                         Publication.status.in_(("scheduled", "awaiting_manual",
                                                                                 "needs_check")))):
        pub.status, pub.last_error = "cancelled", "أُلغي لأن المشروع أُرشف"
        cancelled += 1
    project.status = "archived"
    session.commit()
    return {"status": project.status, "cancelled_publications": cancelled}


def restore(session: Session, project: Project) -> dict:
    project.status = "active"
    session.commit()
    return {"status": project.status}


def delete_everything(session: Session, project: Project, storage=None) -> dict:
    from app.media.library import get_library
    from app.storage.local import LocalStorage

    pid = project.id
    if session.scalar(select(Publication.id).where(Publication.project_id == pid,
                                                   Publication.status == "publishing").limit(1)):
        raise ProjectError("يوجد منشور يُنشر الآن لهذا المشروع؛ انتظر دقيقة ثم أعد المحاولة")
    stats = summary(session, pid)
    item_ids = select(ContentItem.id).where(ContentItem.project_id == pid)
    pub_ids = select(Publication.id).where(Publication.project_id == pid)
    # children first (SQLite does not enforce the foreign keys, so nothing would cascade by itself)
    for stmt in (
        delete(SocialComment).where(SocialComment.project_id == pid),
        delete(CommentRule).where(CommentRule.project_id == pid),
        delete(PostMetric).where(PostMetric.project_id == pid),
        delete(PublicationAttempt).where(PublicationAttempt.publication_id.in_(pub_ids)),
        delete(Publication).where(Publication.project_id == pid),
        delete(ContentStatusHistory).where(ContentStatusHistory.content_item_id.in_(item_ids)),
        delete(ContentVariant).where(ContentVariant.content_item_id.in_(item_ids)),
        delete(DesignAsset).where(DesignAsset.content_item_id.in_(item_ids)),
        delete(VideoAsset).where(VideoAsset.content_item_id.in_(item_ids)),
        delete(DesignJob).where(DesignJob.content_item_id.in_(item_ids)),
        delete(ContentItem).where(ContentItem.project_id == pid),
        delete(CampaignJob).where(CampaignJob.project_id == pid),
        delete(Campaign).where(Campaign.project_id == pid),
        delete(AIRun).where(AIRun.project_id == pid),
        delete(Lesson).where(Lesson.project_id == pid),
        delete(PerformanceAlert).where(PerformanceAlert.project_id == pid),
        delete(SocialConnection).where(SocialConnection.project_id == pid),
        delete(MetaPending).where(MetaPending.project_id == pid),
        delete(AutopilotSettings).where(AutopilotSettings.project_id == pid),
        delete(VoiceNote).where(VoiceNote.project_id == pid),
    ):
        session.execute(stmt)
    session.delete(project)  # brand, audience, products and rules go with it (ORM cascade)
    session.commit()

    # files: rendered designs and campaign videos, the project's media library, its studio videos
    storage = storage or LocalStorage()
    for folder in (f"designs/{pid}", f"videos/{pid}", f"voice/{pid}"):
        try:
            shutil.rmtree(storage._path(folder), ignore_errors=True)
        except ValueError:
            pass
    lib = get_library()
    for m in lib.list(project_id=str(pid)):
        try:
            lib.delete(m["id"])
        except Exception:  # noqa: BLE001 - a missing file must not stop the rest
            log.exception("media %s of deleted project not removed", m.get("id"))
    try:
        from app.studio.service import get_studio

        studio = get_studio()
        for v in studio.list():
            if (v.get("spec") or {}).get("project_id") == str(pid) and v["status"] != "rendering":
                studio.delete(v["id"])
    except Exception:  # noqa: BLE001
        log.exception("studio videos of deleted project not removed")
    stats["deleted_at"] = utcnow().isoformat()
    return stats
