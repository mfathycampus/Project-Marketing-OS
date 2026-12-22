"""Content workflow operations. Every status change goes through `move` so it is validated and logged."""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.content.state_machine import ContentStatus as S, InvalidTransition, transition
from app.models import ContentItem, ContentStatusHistory


def move(session: Session, item: ContentItem, dst: S, note: str = "") -> ContentItem:
    """Validate and apply a transition, recording it in history. Caller commits."""
    if dst is S.APPROVED:  # Muse-voice projects never approve an automatic-voice render
        from app import voice_studio

        blocker = voice_studio.claude_voice_blocker(session, item)
        if blocker:
            raise InvalidTransition(blocker)
    src = item.status
    item.status = transition(src, dst).value
    from app.security import actor_name

    session.add(ContentStatusHistory(content_item_id=item.id, from_status=src, to_status=item.status, note=note,
                                     actor=actor_name() or ("autopilot" if note.startswith("autopilot") else "")))
    return item


def _require_video(session: Session, item: ContentItem) -> None:
    if item.media_type == "video":
        session.refresh(item, ["video_assets"])
        if not item.has_video:
            raise InvalidTransition("هذا المنشور فيديو ولم يُولَّد الفيديو بعد: اضغط «إعادة التصميم» أو «توليد الفيديو» أولًا")


def submit_for_approval(session: Session, item: ContentItem) -> ContentItem:
    _require_video(session, item)
    return move(session, item, S.PENDING_APPROVAL, "submitted")


def approve(session: Session, item: ContentItem, note: str = "") -> ContentItem:
    _require_video(session, item)
    return move(session, item, S.APPROVED, note or "approved")


def reject(session: Session, item: ContentItem, reason: str = "") -> ContentItem:
    return move(session, item, S.REJECTED, reason or "rejected")


def approve_all(session: Session, items: list[ContentItem]) -> dict:
    """Push every design-ready/pending item to APPROVED. Items in other states are reported, not failed."""
    approved, skipped = [], []
    for item in items:
        status = S(item.status)
        if status is S.APPROVED:
            continue
        try:
            _require_video(session, item)
        except InvalidTransition:
            skipped.append({"id": item.id, "status": status.value, "reason": "video_missing"})
            continue
        if status is S.DESIGN_READY:
            submit_for_approval(session, item)
            status = S.PENDING_APPROVAL
        if status is S.PENDING_APPROVAL:
            try:
                approve(session, item)
            except InvalidTransition as exc:  # e.g. waiting for Muse's voice: reported, not fatal
                skipped.append({"id": item.id, "status": status.value, "reason": str(exc)})
                continue
            approved.append(item.id)
        else:
            skipped.append({"id": item.id, "status": status.value})
    return {"approved": approved, "skipped": skipped}


def history(session: Session, item_id: uuid.UUID) -> list[ContentStatusHistory]:
    return list(session.scalars(
        select(ContentStatusHistory).where(ContentStatusHistory.content_item_id == item_id)
        .order_by(ContentStatusHistory.at)
    ))
