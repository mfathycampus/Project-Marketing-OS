"""Pre-flight: will this post really publish on this platform at that time? Checked when it is scheduled,
again shortly before it is due, and shown in the UI, so a problem surfaces while there is time to fix it,
not at 7 pm when the post fails.

errors   = it would certainly fail (scheduling refuses it)
warnings = it will go out, but not as you might expect (e.g. handed over for manual posting)
"""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.schemas import CAPTION_LIMITS
from app.config import settings
from app.models import ContentItem, DesignAsset, SocialConnection, VideoAsset

PLATFORM_AR = {"instagram": "إنستغرام", "facebook": "فيسبوك", "linkedin": "لينكدإن", "tiktok": "تيك توك", "x": "إكس"}
AUTO = ("facebook", "instagram", "linkedin")  # platforms with an automatic publisher


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))


def _caption(item: ContentItem, platform: str) -> str:
    return next((v.caption for v in item.variants if v.platform == platform), item.caption)


def prefetch(session: Session, items: list[ContentItem]) -> dict:
    """What check() looks up, for many posts at once (a list page): three queries instead of four per post."""
    ids = [i.id for i in items]
    projects = {i.project_id for i in items}
    if not ids:
        return {"designed": set(), "videos": set(), "conns": {}}
    return {
        "designed": set(session.scalars(select(DesignAsset.content_item_id).where(DesignAsset.content_item_id.in_(ids)))),
        "videos": set(session.scalars(select(VideoAsset.content_item_id).where(VideoAsset.content_item_id.in_(ids)))),
        "conns": {(c.project_id, c.platform): c for c in session.scalars(
            select(SocialConnection).where(SocialConnection.project_id.in_(projects)))},
    }


def _conn(session: Session, ctx: dict | None, project_id, platform: str, active_only: bool = False):
    if ctx is not None:
        c = ctx["conns"].get((project_id, platform))
        return c if c is None or not active_only or c.status == "active" else None
    q = select(SocialConnection).where(SocialConnection.project_id == project_id, SocialConnection.platform == platform)
    if active_only:
        q = q.where(SocialConnection.status == "active")
    return session.scalar(q)


def check(session: Session, item: ContentItem, platform: str, when: datetime | None = None,
          ctx: dict | None = None) -> dict:
    """`ctx` (from prefetch): the lookups already made for a whole page of posts."""
    name = PLATFORM_AR.get(platform, platform)
    errors, warnings = [], []
    if ctx is not None:
        has_design, has_video = item.id in ctx["designed"], item.id in ctx["videos"]
    else:
        has_design = session.scalar(select(DesignAsset.id).where(DesignAsset.content_item_id == item.id).limit(1)) is not None
        has_video = item.media_type == "video" and session.scalar(
            select(VideoAsset.id).where(VideoAsset.content_item_id == item.id).limit(1)) is not None
    if not has_design:
        errors.append("لا يوجد تصميم لهذا المنشور: ولّد التصميم أولًا")
    if item.media_type == "video" and not has_video:
        errors.append("هذا المنشور فيديو ولم يُولَّد الفيديو بعد")
    caption = _caption(item, platform)
    limit = CAPTION_LIMITS.get(platform)
    if limit and len(caption) > limit:
        errors.append(f"نص {name} أطول من الحد ({len(caption)} من {limit} حرفًا)")

    conn = _conn(session, ctx, item.project_id, platform)
    if platform not in AUTO:
        warnings.append(f"{name}: لا يوجد نشر تلقائي لها بعد؛ سيُجهَّز المنشور لتنشره يدويًا")
    elif conn is None:
        warnings.append(f"{name} غير مربوط: سيُجهَّز المنشور لتنشره يدويًا")
    elif conn.status != "active":
        warnings.append(f"ربط {name} منتهي ({conn.last_error or 'أعد الربط'}): سيتحول للنشر اليدوي حتى تعيد الربط")
    else:
        exp = _aware(conn.expires_at)
        due = _aware(when) or datetime.now(timezone.utc)
        if exp is not None and exp <= due:
            errors.append(f"ينتهي ربط {name} يوم {exp.date().isoformat()} قبل موعد النشر: أعد الربط أولًا")
        if platform == "instagram":
            fb = _conn(session, ctx, item.project_id, "facebook", active_only=True)
            if not settings.public_base_url and item.media_type != "video" and fb is None:
                errors.append("إنستغرام يحتاج رابطًا عامًا للصورة: اربط صفحة فيسبوك أو اضبط PUBLIC_BASE_URL")
            if not settings.public_base_url and item.media_type == "video":
                warnings.append("ريلز إنستغرام بدون PUBLIC_BASE_URL يُرفع مباشرة وقد يرفضه إنستغرام")
    if when is not None and _aware(when) < datetime.now(timezone.utc):
        warnings.append("موعده فات؛ سيُنشر خلال دقائق")
    return {"platform": platform, "ok": not errors, "errors": errors, "warnings": warnings,
            "mode": "auto" if platform in AUTO and conn is not None and conn.status == "active" else "manual"}


def check_item(session: Session, item: ContentItem, when: datetime | None = None) -> list[dict]:
    from app.publishing.service import platforms_of

    return [check(session, item, p, when) for p in platforms_of(item)]
