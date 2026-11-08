"""Comments on the project's published posts (Facebook and Instagram).

Every few minutes the worker reads the new comments on posts published in the last two weeks, then:
- a comment with a rule's keyword ("اكتب معين وهبعتلك الرابط") gets the rule's private message right away
  (Meta's "private reply": one message per comment, within 7 days), plus the rule's short public reply if any;
  the same person gets a rule's message once;
- every other comment gets an answer drafted by the AI in the brand's voice, which waits in the comments tab
  until someone approves (or edits) it. Nothing the AI wrote is posted without a person.
Only the official Graph API is used: no likes, no comments on other accounts, no messages to people who did
not write to the page first.
"""
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.orchestrator import normalize_ar
from app.config import settings
from app.db import utcnow
from app.designs.canva.crypto import decrypt
from app.models import CommentRule, ContentItem, Publication, SocialComment, SocialConnection

log = logging.getLogger("comments")
PLATFORMS = ("facebook", "instagram")
PRIVATE_REPLY_DAYS = 7
DRAFT_BATCH = 20
WAITING = ("new", "draft", "failed")
PERMISSION_CODES = {3, 10, 200, 230, 551}  # missing permission / feature not allowed for the app


class CommentError(RuntimeError):
    pass


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return _aware(datetime.fromisoformat(s.replace("Z", "+00:00").replace("+0000", "+00:00")))
    except ValueError:
        return None


def _client(client=None):
    if client is not None:
        return client
    from app.social.meta import MetaClient
    return MetaClient()


def explain(exc: Exception, what: str = "") -> str:
    """The platform's refusal in words the owner can act on."""
    code = getattr(exc, "code", None)
    msg = str(exc)
    if code == 190:
        return "انتهى ربط الحساب: أعد ربط فيسبوك وإنستغرام من تبويب النشر"
    if code in PERMISSION_CODES or "permission" in msg.lower():
        hint = ("الرسائل الخاصة تحتاج موافقة Meta على صلاحية الرسائل (App Review) لترسل لأي شخص غير مسجّل في التطبيق"
                if what == "dm" else "اضغط «طلب صلاحيات التعليقات» في تبويب التعليقات ووافق على الصلاحيات")
        return f"Meta رفضت لعدم وجود صلاحية ({code}): {hint}"
    if what == "dm" and ("window" in msg.lower() or code == 10903):
        return "فات أكثر من 7 أيام على التعليق، أو اترسلت له رسالة قبل كده"
    return f"Meta رفضت: {msg}"[:400]


def matches(keyword: str, text: str) -> bool:
    """The keyword appears in the comment as a word (spelling forms folded: معين = مُعين = معيّن)."""
    k = normalize_ar(keyword).strip()
    if not k:
        return False
    return re.search(rf"(?<!\w)(?:[وبفل]|ال)?{re.escape(k)}(?!\w)", normalize_ar(text)) is not None


def _active(session: Session, project_id: uuid.UUID, platform: str) -> SocialConnection | None:
    return session.scalar(select(SocialConnection).where(
        SocialConnection.project_id == project_id, SocialConnection.platform == platform,
        SocialConnection.status == "active"))


def _page_id(session: Session, project_id: uuid.UUID) -> str | None:
    fb = session.scalar(select(SocialConnection).where(SocialConnection.project_id == project_id,
                                                       SocialConnection.platform == "facebook"))
    return fb.account_id if fb else None


def _own(conn: SocialConnection, row: dict) -> bool:
    """The page's own replies are not comments to answer."""
    name = (row.get("author_name") or "").lstrip("@").lower()
    return bool(row.get("author_id") and row["author_id"] == conn.account_id) or (
        bool(name) and name == (conn.account_name or "").lstrip("@").lower())


# ---------- reading ----------
def sync(session: Session, project_id: uuid.UUID | None = None, client=None, now: datetime | None = None) -> dict:
    """Read new comments on recent posts and run the keyword rules on them."""
    now = now or utcnow()
    client = _client(client)
    q = select(Publication).where(Publication.status == "published", Publication.platform.in_(PLATFORMS),
                                  Publication.external_id.is_not(None),
                                  Publication.published_at >= now - timedelta(days=settings.comments_days))
    if project_id:
        q = q.where(Publication.project_id == project_id)
    found, errors, fresh = 0, 0, []
    for pub in session.scalars(q).all():
        conn = _active(session, pub.project_id, pub.platform)
        if conn is None:
            continue
        try:
            rows = client.comments(pub.platform, pub.external_id, decrypt(conn.token_enc))
        except Exception as exc:  # noqa: BLE001 - one post must not stop the rest
            conn.comments_error = explain(exc)
            errors += 1
            session.commit()
            continue
        conn.comments_error = None
        known = set(session.scalars(select(SocialComment.external_id).where(
            SocialComment.platform == pub.platform, SocialComment.external_id.in_([r["id"] for r in rows]))))
        for r in rows:
            if r["id"] in known or _own(conn, r) or not (r.get("text") or "").strip():
                continue
            c = SocialComment(project_id=pub.project_id, publication_id=pub.id, platform=pub.platform,
                              external_id=r["id"], author_id=r.get("author_id") or "",
                              author_name=r.get("author_name") or "", text=r["text"].strip(),
                              commented_at=_parse_time(r.get("at")) or now)
            session.add(c)
            fresh.append(c)
            found += 1
        session.commit()
    by_rule = sum(1 for c in fresh if apply_rules(session, c, client, now))
    return {"new": found, "by_rule": by_rule, "errors": errors}


# ---------- keyword rules ----------
def rules_for(session: Session, project_id: uuid.UUID) -> list[CommentRule]:
    return list(session.scalars(select(CommentRule).where(CommentRule.project_id == project_id)
                                .order_by(CommentRule.created_at)))


def apply_rules(session: Session, c: SocialComment, client=None, now: datetime | None = None) -> bool:
    """Send the first matching rule's private message (and public reply). True when a rule matched."""
    now = now or utcnow()
    pub = session.get(Publication, c.publication_id) if c.publication_id else None
    rule = next((r for r in rules_for(session, c.project_id) if r.active and matches(r.keyword, c.text)
                 and (r.content_item_id is None or (pub and r.content_item_id == pub.content_item_id))), None)
    if rule is None:
        return False
    client = _client(client)
    conn = _active(session, c.project_id, c.platform)
    c.handled_by, c.dm_rule_id, c.kind = f"rule:{rule.keyword}", rule.id, "lead"
    if conn is None:
        c.status, c.error = "failed", "الحساب غير مربوط"
        session.commit()
        return True
    token = decrypt(conn.token_enc)
    again = c.author_id and session.scalar(select(SocialComment.id).where(
        SocialComment.project_id == c.project_id, SocialComment.dm_rule_id == rule.id,
        SocialComment.author_id == c.author_id, SocialComment.dm_status == "sent", SocialComment.id != c.id).limit(1))
    old = _aware(c.commented_at) and now - _aware(c.commented_at) > timedelta(days=PRIVATE_REPLY_DAYS)
    page_id = _page_id(session, c.project_id)
    errors = []
    if again or old or not page_id:
        c.dm_status = "skipped"
        if not page_id:
            errors.append("لا توجد صفحة فيسبوك مربوطة لإرسال الرسالة")
    else:
        try:
            client.private_reply(page_id, token, c.external_id, rule.message)
            c.dm_status = "sent"
            rule.sent_count = (rule.sent_count or 0) + 1
        except Exception as exc:  # noqa: BLE001
            c.dm_status = "failed"
            errors.append(explain(exc, "dm"))
    if rule.public_reply.strip():
        try:
            c.reply_external_id = client.reply_comment(c.platform, c.external_id, token, rule.public_reply.strip())
            c.reply_text, c.replied_at = rule.public_reply.strip(), now
        except Exception as exc:  # noqa: BLE001
            errors.append(explain(exc))
    c.error = " — ".join(errors) or None
    c.status = "sent" if (c.dm_status == "sent" or c.replied_at) else ("failed" if errors else "ignored")
    session.commit()
    return True


# ---------- AI answers (wait for approval) ----------
def draft(session: Session, project_id: uuid.UUID, llm) -> int:
    """Write an answer for the comments that have none yet. Returns how many were drafted."""
    from app.ai.orchestrator import AIOrchestrator

    todo = list(session.scalars(select(SocialComment).where(SocialComment.project_id == project_id,
                                                            SocialComment.status == "new")
                                .order_by(SocialComment.commented_at).limit(DRAFT_BATCH)))
    if not todo:
        return 0
    posts = {}
    for c in todo:
        pub = session.get(Publication, c.publication_id) if c.publication_id else None
        item = session.get(ContentItem, pub.content_item_id) if pub else None
        posts[c.id] = item
    out = AIOrchestrator(session, llm).draft_comment_replies(project_id, todo, posts)
    for c in todo:
        r = out.get(c.id)
        if r is None:
            continue
        c.kind, c.reply_text, c.handled_by = r["kind"], r["reply"], "ai"
        c.status = "ignored" if r["kind"] == "spam" and not r["reply"] else "draft"
    session.commit()
    return len(out)


def send_reply(session: Session, c: SocialComment, text: str, by: str = "", client=None) -> SocialComment:
    text = (text or "").strip()
    if not text:
        raise CommentError("اكتب الرد أولًا")
    if c.status == "sent" and c.reply_external_id:
        raise CommentError("تم الرد على هذا التعليق من قبل")
    conn = _active(session, c.project_id, c.platform)
    if conn is None:
        raise CommentError("الحساب غير مربوط: اربطه من تبويب النشر")
    try:
        c.reply_external_id = _client(client).reply_comment(c.platform, c.external_id, decrypt(conn.token_enc), text)
    except Exception as exc:  # noqa: BLE001
        c.error = explain(exc)
        c.status = "failed"
        session.commit()
        raise CommentError(c.error) from exc
    c.reply_text, c.replied_at, c.status, c.error = text, utcnow(), "sent", None
    c.handled_by = by or c.handled_by
    session.commit()
    return c


# ---------- views ----------
def as_dict(session: Session, c: SocialComment, items: dict | None = None) -> dict:
    pub = session.get(Publication, c.publication_id) if c.publication_id else None
    item = None
    if pub:
        item = (items or {}).get(pub.content_item_id) or session.get(ContentItem, pub.content_item_id)
    return {"id": str(c.id), "platform": c.platform, "author": c.author_name, "text": c.text,
            "at": _aware(c.commented_at).isoformat() if c.commented_at else None, "status": c.status, "kind": c.kind,
            "reply": c.reply_text, "replied_at": _aware(c.replied_at).isoformat() if c.replied_at else None,
            "handled_by": c.handled_by, "dm_status": c.dm_status, "error": c.error,
            "post": {"headline": item.headline if item else "", "url": pub.external_url if pub else None}}


def listing(session: Session, project_id: uuid.UUID, show: str = "waiting", limit: int = 100) -> list[dict]:
    q = select(SocialComment).where(SocialComment.project_id == project_id)
    if show == "waiting":
        q = q.where(SocialComment.status.in_(WAITING))
    return [as_dict(session, c) for c in session.scalars(q.order_by(SocialComment.commented_at.desc()).limit(limit))]


def waiting_count(session: Session, project_id: uuid.UUID) -> int:
    return session.scalar(select(func.count()).select_from(SocialComment).where(
        SocialComment.project_id == project_id, SocialComment.status.in_(WAITING))) or 0


def state(session: Session, project_id: uuid.UUID) -> dict:
    conns = session.scalars(select(SocialConnection).where(SocialConnection.project_id == project_id,
                                                           SocialConnection.platform.in_(PLATFORMS))).all()
    return {"connected": [c.platform for c in conns if c.status == "active"],
            "errors": {c.platform: c.comments_error for c in conns if c.comments_error},
            "polling_minutes": settings.comments_poll_minutes}


def run_all(session: Session, client=None, llm=None) -> dict:
    """The worker's step: read comments for every project, then draft answers where the AI is available."""
    res = sync(session, client=client)
    drafted = 0
    pids = set(session.scalars(select(SocialComment.project_id).where(SocialComment.status == "new").distinct()))
    if pids:
        try:
            if llm is None:
                from app.ai.provider import get_provider
                llm = get_provider()
        except Exception:  # noqa: BLE001 - no AI configured: comments still wait, without a draft
            log.warning("comments: no AI provider, answers not drafted")
            return res | {"drafted": 0}
        for pid in pids:
            try:
                drafted += draft(session, pid, llm)
            except Exception:  # noqa: BLE001
                session.rollback()
                log.exception("comment drafts failed for project %s", pid)
    return res | {"drafted": drafted}
