import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from app.config import settings
from app.content.state_machine import ContentStatus
from app.db import utcnow
from app.models import Campaign, ContentItem, DesignAsset, Project, Publication, PublicationAttempt, VideoAsset
from app.models.publication import ACTIVE_STATUSES as ACTIVE  # one list for the code and the DB unique index
from app.social.provider import ManualProvider, PermanentPublishError, PublishPayload, get_social_provider
from app.storage.local import LocalStorage


class PublishingError(ValueError):
    pass


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def local_to_utc(day: date, hhmm: str, tz_name: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)


def platforms_of(item: ContentItem) -> list[str]:
    """The item's own platform first, then the platforms of its variants."""
    return [item.platform, *[v.platform for v in item.variants]]


HASHTAG_PLATFORMS = ("instagram", "facebook", "linkedin", "tiktok", "x")


def _standing(item: ContentItem):
    """The brand's standing call to action, looked up once per project for a few seconds (a page of 100 posts
    asks once, and a long-lived session still sees a change soon)."""
    import time as _time

    from app.content import voice

    db = object_session(item)
    if db is None or not item.project_id:
        return None
    cache = db.info.setdefault("standing_cta", {})
    hit = cache.get(item.project_id)
    if hit and _time.monotonic() - hit[0] < 30:
        return hit[1]
    charter = voice.standing(db.get(Project, item.project_id))
    cache[item.project_id] = (_time.monotonic(), charter)
    return charter


def caption_for(item: ContentItem, platform: str) -> str:
    """The caption as published: the platform's variant (or the main caption), the brand's standing call to
    action (Facebook, Instagram), then the item's hashtags, as many as fit the platform's limit."""
    from app.ai.orchestrator import clean_hashtags
    from app.ai.schemas import CAPTION_LIMITS

    from app.content import voice

    limit = CAPTION_LIMITS.get(platform, 2200)
    caption = next((v.caption for v in item.variants if v.platform == platform), item.caption)
    caption = voice.with_standing_cta(caption, _standing(item), platform, limit)  # the fixed closing line
    tags = [t for t in clean_hashtags((item.design or {}).get("hashtags") or []) if t not in caption]
    if platform not in HASHTAG_PLATFORMS or not tags:
        return caption
    while tags and len(caption) + 2 + len(" ".join(tags)) > limit:
        tags.pop()
    return f"{caption}\n\n{' '.join(tags)}" if tags else caption


def schedule(session: Session, item: ContentItem, when: datetime, platform: str | None = None) -> Publication:
    platform = platform or item.platform
    if item.status != ContentStatus.APPROVED.value:
        raise PublishingError("only approved content can be scheduled")
    from app import voice_studio

    blocker = voice_studio.claude_voice_blocker(session, item)
    if blocker:
        raise PublishingError(blocker)
    if platform not in platforms_of(item):
        raise PublishingError(f"this content has no {platform} version; add the platform first")
    exists = session.scalar(select(Publication).where(
        Publication.content_item_id == item.id, Publication.platform == platform,
        Publication.status.in_(ACTIVE)))
    if exists:
        raise PublishingError("this content is already scheduled or published on this platform")
    from app.publishing.preflight import check

    result = check(session, item, platform, _aware(when))
    if result["errors"]:
        raise PublishingError("؛ ".join(result["errors"]))
    provider = get_social_provider(platform, session, item.project_id)
    pub = Publication(content_item_id=item.id, project_id=item.project_id, platform=platform,
                      provider=provider.name, status="scheduled", scheduled_at=_aware(when))
    session.add(pub)
    return pub


def schedule_campaign(session: Session, campaign: Campaign, hhmm: str | None = None) -> dict:
    hhmm = hhmm or settings.publish_default_time
    created, skipped = [], []
    for item in campaign.items:
        result = schedule_item_committed(session, item, hhmm)
        created.extend(result["created"])
        skipped.extend(result["skipped"])
    return {"scheduled": len(created), "skipped": skipped}


def schedule_item(session: Session, item: ContentItem, hhmm: str | None = None) -> dict:
    """Create one idempotent publication per platform version of an approved item."""
    project = session.get(Project, item.project_id)
    hhmm = hhmm or settings.publish_default_time
    if item.status != ContentStatus.APPROVED.value or item.planned_date is None:
        return {"created": [], "skipped": [{"id": item.id, "reason": "not approved or no date"}]}
    when = local_to_utc(item.planned_date, item.planned_time or hhmm, project.timezone)
    if when < utcnow():  # approved after its time: publish shortly instead of leaving a gap
        when = utcnow() + timedelta(minutes=2)
    created, skipped = [], []
    for platform in platforms_of(item):
        try:
            created.append(schedule(session, item, when, platform))
        except PublishingError as exc:
            skipped.append({"id": item.id, "reason": f"{platform}: {exc}"})
    return {"created": created, "skipped": skipped}


def schedule_item_committed(session: Session, item: ContentItem, hhmm: str | None = None) -> dict:
    """schedule_item + commit, safe against a concurrent writer (web approval vs. autopilot worker).

    The unique index rejects a second live publication for the same item and platform. If another
    process got there first, roll back and run again: the second pass sees its row and skips."""
    for _ in range(3):
        result = schedule_item(session, item, hhmm)
        try:
            session.commit()
            return result
        except IntegrityError:
            session.rollback()
            session.refresh(item)
    # still clashing after three passes: another writer keeps winning; what it created is live, nothing is doubled
    return {"created": [], "skipped": [{"id": item.id, "reason": "conflict: scheduled by another process"}]}


def commit_or_conflict(session: Session) -> None:
    """Commit a publication change; a clash with another live publication becomes a PublishingError."""
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise PublishingError("هذا المنشور مجدول أو منشور بالفعل على هذه المنصة") from exc


def reschedule(pub: Publication, when: datetime) -> Publication:
    if pub.status not in ("scheduled", "failed"):
        raise PublishingError(f"cannot reschedule a {pub.status} publication")
    pub.scheduled_at, pub.status, pub.last_error = _aware(when), "scheduled", None
    return pub


def cancel(pub: Publication) -> Publication:
    if pub.status not in ("scheduled", "awaiting_manual", "failed", "needs_check"):
        raise PublishingError(f"cannot cancel a {pub.status} publication")
    pub.status = "cancelled"
    return pub


def retry(pub: Publication) -> Publication:
    if pub.status != "failed":
        raise PublishingError("only failed publications can be retried")
    pub.status, pub.scheduled_at, pub.attempts, pub.last_error = "scheduled", utcnow(), 0, None
    return pub


def confirm_retry(pub: Publication) -> Publication:
    """Explicitly resume a crash-interrupted publication after checking the platform."""
    if pub.status != "needs_check":
        raise PublishingError("only needs_check publications can be confirmed")
    pub.status, pub.scheduled_at, pub.last_error = "scheduled", utcnow(), None
    return pub


def external_id_from_url(platform: str, url: str | None) -> str | None:
    """Video/post id from a manually published URL, so comment reading can find it.
    YouTube watch/shorts/live/youtu.be, TikTok /video/<id>, LinkedIn post URN."""
    if not url:
        return None
    import re
    from urllib.parse import parse_qs, unquote, urlparse
    u = urlparse(url.strip())
    if platform == "youtube":
        if u.hostname and "youtu.be" in u.hostname:
            return u.path.strip("/").split("/")[0] or None
        if q := parse_qs(u.query).get("v"):
            return q[0]
        m = re.search(r"/(?:shorts|live|embed)/([\w-]{6,})", u.path)
        return m.group(1) if m else None
    if platform == "tiktok":
        m = re.search(r"/video/(\d+)", u.path)
        return m.group(1) if m else None
    if platform == "linkedin":
        m = re.search(r"urn:li:(?:share|ugcPost|activity):\d+", unquote(url))
        return m.group(0) if m else None
    return None


def mark_published(pub: Publication, url: str | None = None) -> Publication:
    if pub.status not in ("awaiting_manual", "scheduled", "failed", "needs_check"):
        raise PublishingError(f"cannot mark a {pub.status} publication as published")
    pub.status, pub.published_at, pub.external_url = "published", utcnow(), url or pub.external_url
    pub.external_id = pub.external_id or external_id_from_url(pub.platform, pub.external_url)
    return pub


def claim_due(session: Session, now: datetime | None = None) -> uuid.UUID | None:
    """Atomically flip one due 'scheduled' publication to 'publishing'. Safe with several workers."""
    now = now or utcnow()
    due = session.scalars(select(Publication).where(
        Publication.status == "scheduled", Publication.scheduled_at <= now
    ).order_by(Publication.scheduled_at)).all()
    pid = None
    for pub in due:  # a file-swap render in flight: wait for the new file, never publish the old voice
        item = session.get(ContentItem, pub.content_item_id)
        if item is not None and (item.design or {}).get("preserve_status"):
            continue
        pid = pub.id
        break
    if pid is None:
        return None
    claimed = session.execute(update(Publication).where(
        Publication.id == pid, Publication.status == "scheduled").values(status="publishing")).rowcount
    session.commit()
    return pid if claimed else None


# Which rendered size each platform's feed gets. Instagram and Facebook show 4:5 biggest on phones (and Instagram's
# profile grid crops squares to 3:4); a 9:16 story design posted to a feed would be letterboxed.
FEED_ASSET = {"instagram": "instagram_feed", "facebook": "instagram_feed", "linkedin": "linkedin", "x": "x",
              "tiktok": "tiktok"}


def run_publication(session: Session, pub_id: uuid.UUID, storage: LocalStorage | None = None) -> Publication:
    pub = session.get(Publication, pub_id)
    item = session.get(ContentItem, pub.content_item_id)
    storage = storage or LocalStorage()
    asset = session.scalar(select(DesignAsset).where(DesignAsset.content_item_id == item.id)
                           .order_by(DesignAsset.created_at.desc()))
    image = None
    shaped = (item.design or {}).get("platform_assets", {}).get(FEED_ASSET.get(pub.platform, pub.platform))
    for key in ([shaped["storage_key"]] if shaped else []) + ([asset.storage_key] if asset is not None else []):
        try:  # the layout drawn for this platform's feed shape; the base design only when there is none
            image = storage.get(key)
            break
        except OSError:
            continue
    video = None
    if item.media_type == "video":
        vasset = session.scalar(select(VideoAsset).where(VideoAsset.content_item_id == item.id)
                                .order_by(VideoAsset.created_at.desc()))
        try:
            video = storage.get(vasset.storage_key) if vasset else None
        except OSError:
            video = None
    pub.attempts += 1
    attempt = PublicationAttempt(publication_id=pub.id, attempt_no=pub.attempts, started_at=utcnow(), status="started")
    session.add(attempt)
    session.commit()
    try:
        from app import voice_studio

        blocker = voice_studio.claude_voice_blocker(session, item)
        if blocker:  # last line of defence: a wrong-voice render never reaches a platform
            raise PermanentPublishError(blocker)
        if item.media_type == "video" and video is None:
            raise PermanentPublishError("لا يوجد فيديو لهذا المنشور: ولّد التصميم أولًا")
        provider = get_social_provider(pub.platform, session, pub.project_id)
        if video is not None and not getattr(provider, "supports_video", False):
            provider = ManualProvider()  # platform adapter cannot post video yet: hand it to a person
        pub.provider = provider.name
        result = provider.publish(PublishPayload(
            platform=pub.platform, headline=item.headline, caption=caption_for(item, pub.platform), cta=item.cta, image=image,
            item_id=item.id, project_id=pub.project_id, video=video,
            has_cover=bool((item.design or {}).get("platform_assets", {}).get("reel_cover"))))
    except Exception as exc:  # noqa: BLE001 - recorded, retried with backoff
        pub.last_error = str(exc)[:1000]
        attempt.status, attempt.error, attempt.finished_at = "failed", pub.last_error, utcnow()
        if isinstance(exc, PermanentPublishError):
            pub.status = "failed"  # retrying cannot help
        elif pub.attempts < settings.publish_max_attempts:
            pub.status, pub.scheduled_at = "scheduled", utcnow() + timedelta(minutes=5 * pub.attempts)
        else:
            pub.status = "failed"
        session.commit()
        if pub.status == "failed":
            from app import notify
            notify.send(f"فشل نشر «{item.headline}» على {pub.platform}: {pub.last_error[:300]}",
                        link=f"/ui/#/p/{pub.project_id}/publish")
        return pub
    pub.status, pub.external_id, pub.external_url, pub.last_error = result.status, result.external_id, result.external_url, None
    attempt.status, attempt.external_id, attempt.external_url, attempt.finished_at = result.status, result.external_id, result.external_url, utcnow()
    attempt.response = {"provider": pub.provider, "status": result.status}
    if result.status == "published":
        pub.published_at = utcnow()
    session.commit()
    return pub


def recover_stuck(session: Session) -> int:
    n = session.execute(update(Publication).where(Publication.status == "publishing").values(status="needs_check")).rowcount
    session.commit()
    return n or 0
