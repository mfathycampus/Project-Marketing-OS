"""Comments on the project's published posts (Facebook, Instagram, YouTube, TikTok only).

LinkedIn is permanently excluded from the «تجربة» rule (owner decision 2026-12-21: no registered
company, and LinkedIn comment access needs Community Management API approval with legal details).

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

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import trial_codes
from app.ai.orchestrator import normalize_ar
from app.config import settings
from app.db import utcnow
from app.designs.canva.crypto import decrypt
from app.models import CommentRule, ContentItem, Publication, SocialComment, SocialConnection

log = logging.getLogger("comments")
PLATFORMS = ("facebook", "instagram", "youtube", "tiktok")  # the four «تجربة» platforms; never LinkedIn
META_PLATFORMS = ("facebook", "instagram")  # private reply exists here: the code goes in a DM
CLAIM_PLATFORMS = ("youtube", "tiktok")  # no private reply: one-time claim link, never the code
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


def _platform_client(client=None):
    if client is not None:
        return client
    from app.social.platform_comments import PlatformCommentsClient
    return PlatformCommentsClient()


def _read_comments(client, pub, conn, token):
    if pub.platform in META_PLATFORMS:
        return _client(client).comments(pub.platform, pub.external_id, token)
    return _platform_client(client).comments(pub.platform, pub.external_id, token, conn.account_id)


def _token(session, conn) -> str:
    from app.social.connect import fresh_token
    return fresh_token(session, conn)


def _reply(client, c, conn, token, text, pub=None):
    if c.platform in META_PLATFORMS:
        return _client(client).reply_comment(c.platform, c.external_id, token, text)
    # YouTube/TikTok reply to the comment (TikTok also needs the video id in object_id).
    return _platform_client(client).reply_comment(
        c.platform, c.external_id, token, text, conn.account_id,
        object_id=pub.external_id if pub is not None else "")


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
    recent = now - timedelta(days=settings.comments_days)
    # older posts are read too once they got the standing call-to-action comment ("write تجربة"), less often
    q = select(Publication).where(Publication.status == "published", Publication.platform.in_(PLATFORMS),
                                  or_(Publication.external_id.is_not(None), Publication.external_url.is_not(None)),
                                  or_(Publication.published_at >= recent,
                                      Publication.cta_commented_at >= now - timedelta(days=settings.cta_watch_days)))
    if project_id:
        q = q.where(Publication.project_id == project_id)
    found, errors, fresh = 0, 0, []
    for pub in session.scalars(q).all():
        conn = _active(session, pub.project_id, pub.platform)
        if conn is None:
            continue
        checked = _aware(pub.comments_checked_at)
        if (project_id is None and _aware(pub.published_at) and _aware(pub.published_at) < recent and checked
                and now - checked < timedelta(minutes=settings.old_posts_check_minutes)):
            continue
        if not pub.external_id and pub.external_url:
            from app.publishing.service import external_id_from_url
            pub.external_id = external_id_from_url(pub.platform, pub.external_url)
            if not pub.external_id:
                continue
        pub.comments_checked_at = now
        try:
            rows = _read_comments(client, pub, conn, _token(session, conn))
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
    # YouTube videos uploaded by hand outside Marketing OS have no Publication row, so the
    # per-publication scan above never sees their comments (the first Maeen Short was one).
    # Read the channel's newest comment threads too; known ids dedupe against the scan above.
    yt_q = select(SocialConnection).where(SocialConnection.platform == "youtube",
                                          SocialConnection.status == "active")
    if project_id:
        yt_q = yt_q.where(SocialConnection.project_id == project_id)
    for conn in session.scalars(yt_q).all():
        reader = _platform_client(client)
        if not hasattr(reader, "youtube_channel_comments"):
            continue
        try:
            rows = reader.youtube_channel_comments(conn.account_id, _token(session, conn))
        except Exception as exc:  # noqa: BLE001 - surface it, never skip silently
            conn.comments_error = explain(exc)
            errors += 1
            session.commit()
            continue
        conn.comments_error = None
        known = set(session.scalars(select(SocialComment.external_id).where(
            SocialComment.platform == "youtube",
            SocialComment.external_id.in_([r["id"] for r in rows])))) if rows else set()
        for r in rows:
            at = _parse_time(r.get("at"))
            if r["id"] in known or _own(conn, r) or not (r.get("text") or "").strip():
                continue
            if at is not None and at < recent:
                continue
            c = SocialComment(project_id=conn.project_id, publication_id=None, platform="youtube",
                              external_id=r["id"], author_id=r.get("author_id") or "",
                              author_name=r.get("author_name") or "", text=r["text"].strip(),
                              commented_at=at or now)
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


def _codes_today(session: Session, project_id, now: datetime) -> int:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return session.scalar(select(func.count()).select_from(SocialComment).where(
        SocialComment.project_id == project_id, SocialComment.trial_code.is_not(None),
        SocialComment.code_issued_at >= day)) or 0


def _message(session: Session, rule: CommentRule, c: SocialComment, http=None,
             now: datetime | None = None) -> str:
    """The rule's private message; {code} becomes one new free-plan code for this person (kept on the comment,
    so a retry sends the same code instead of issuing another). Daily cap per project; the owner is notified
    after every issuance (never with the code itself)."""
    if not trial_codes.wants_code(rule.message):
        return rule.message
    if not c.trial_code:
        now = now or utcnow()
        cap = settings.code_daily_cap
        if cap <= 0 or _codes_today(session, c.project_id, now) >= cap:
            raise trial_codes.TrialCodeError(
                f"وصلنا حد أكواد اليوم ({cap})، هيتبعت الكود بكرة أو راجع الإعدادات")
        key = decrypt(rule.code_key_enc) if rule.code_key_enc else ""
        if (rule.code_tier or "free") == "free":
            rule.code_days = trial_codes.FREE_CODE_DAYS  # heal an old rule that still says 7
        c.trial_code = trial_codes.issue(rule.code_server, key,
                                         trial_codes.effective_days(rule.code_days, rule.code_tier),
                                         note=f"{c.platform} · {c.author_name}"[:120], http=http,
                                         tier=rule.code_tier or "free",
                                         request_id=f"mos-{c.id}")
        c.code_issued_at = now
        session.commit()
        try:
            from app import notify
            notify.send(f"🎟️ اتصدر كود خطة مجانية جديد لطالب «تجربة» على {c.platform} "
                        f"({c.author_name or 'بدون اسم'}) — {_codes_today(session, c.project_id, now)}/{cap} النهاردة. "
                        "الكود وصل له (رسالة خاصة أو رابط استلام حسب المنصة).",
                        link=f"/ui/#/p/{c.project_id}/comments")
        except Exception:  # noqa: BLE001 - a failed notice must not undo the issuance
            log.exception("code issuance notice failed")
    return trial_codes.render_message(rule.message, c.trial_code)


def _apply_claim_rule(session, c, rule, conn, token, again, client, now, code_http, pub) -> bool:
    """YouTube/TikTok: no private reply, so the public reply carries a one-time claim
    link bound to this comment/person. The code itself is never posted publicly."""
    from app import claim_codes
    errors = []
    if again:
        c.dm_status = "skipped"  # same person already got their code/link for this rule
        text = "بعتنا لك رابط استلام الكود قبل كده 🎟️ لو انتهى، اكتب «تجربة» بعدين وهنبعت جديد."
    elif trial_codes.wants_code(rule.message):
        try:
            _message(session, rule, c, code_http, now)  # issues + stores the code, sends nothing
            url = claim_codes.make_claim(session, c, now)
            text = (f"أهلًا بيك 🎟️ استلم كود الخطة المجانية (30 دقيقة كل شهر) من الرابط ده، "
                    f"بيشتغل مرة واحدة وينتهي خلال {settings.claim_link_hours} ساعة:\n{url}")
            c.dm_status = "sent"
        except trial_codes.TrialCodeError as exc:
            c.dm_status = "failed"
            errors.append(str(exc))
            text = ""
    else:
        text = rule.public_reply.strip() or rule.message
        c.dm_status = "sent"
    if text and not c.reply_external_id:
        try:
            c.reply_external_id = _reply(client, c, conn, token, text, pub)
            c.reply_text, c.replied_at = text, now
            if c.dm_status == "sent":
                rule.sent_count = (rule.sent_count or 0) + 1
        except Exception as exc:  # noqa: BLE001
            if c.dm_status == "sent":
                c.dm_status = "failed"
            errors.append(explain(exc))
    c.error = " — ".join(errors) or None
    c.status = "sent" if c.replied_at else ("failed" if errors else "ignored")
    session.commit()
    return True


def apply_rules(session: Session, c: SocialComment, client=None, now: datetime | None = None,
                code_http=None) -> bool:
    """Send the first matching rule's private message (and public reply). True when a rule matched."""
    now = now or utcnow()
    if c.platform not in PLATFORMS:
        return False  # e.g. LinkedIn: permanently outside the «تجربة» rule, never answered with a code
    pub = session.get(Publication, c.publication_id) if c.publication_id else None
    rule = next((r for r in rules_for(session, c.project_id) if r.active and matches(r.keyword, c.text)
                 and (r.content_item_id is None or (pub and r.content_item_id == pub.content_item_id))), None)
    if rule is None:
        return False
    conn = _active(session, c.project_id, c.platform)
    c.handled_by, c.dm_rule_id, c.kind = f"rule:{rule.keyword}", rule.id, "lead"
    if conn is None:
        c.status, c.error = "failed", "الحساب غير مربوط"
        session.commit()
        return True
    try:
        token = _token(session, conn)
    except Exception as exc:  # noqa: BLE001 - expired link must say so, not crash the rule
        c.status, c.error = "failed", str(exc)
        session.commit()
        return True
    same_person = []
    if c.author_id:
        same_person.append(SocialComment.author_id == c.author_id)
    if (c.author_name or "").strip():
        same_person.append(func.lower(SocialComment.author_name) == c.author_name.strip().lower())
    again = same_person and session.scalar(select(SocialComment.id).where(
        SocialComment.project_id == c.project_id, SocialComment.dm_rule_id == rule.id,
        or_(*same_person), SocialComment.dm_status == "sent", SocialComment.id != c.id).limit(1))
    if c.platform in CLAIM_PLATFORMS:
        return _apply_claim_rule(session, c, rule, conn, token, bool(again), client, now, code_http, pub)
    old = _aware(c.commented_at) and now - _aware(c.commented_at) > timedelta(days=PRIVATE_REPLY_DAYS)
    page_id = _page_id(session, c.project_id)
    errors = []
    if again or old or not page_id:
        c.dm_status = "skipped"
        if not page_id:
            errors.append("لا توجد صفحة فيسبوك مربوطة لإرسال الرسالة")
    else:
        try:
            _client(client).private_reply(page_id, token, c.external_id, _message(session, rule, c, code_http, now))
            c.dm_status = "sent"
            rule.sent_count = (rule.sent_count or 0) + 1
        except trial_codes.TrialCodeError as exc:
            c.dm_status = "failed"
            errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001
            c.dm_status = "failed"
            errors.append(explain(exc, "dm"))
    # The public reply must say what actually happened: "we sent you a message" only when a
    # message went now; a repeat requester is told it went before, not that a new one was sent.
    public_text = rule.public_reply.strip()
    if not public_text:
        pass  # no public reply configured for this rule
    elif again:
        public_text = "بعتنا لك الكود في رسالة خاصة قبل كده 📩 لو ما وصلكش، راجع طلبات الرسائل."
    elif old:
        public_text = (f"ما قدرناش نبعت لك رسالة خاصة على التعليق ده لمرور أكثر من {PRIVATE_REPLY_DAYS} أيام؛ "
                       f"اكتب «{rule.keyword}» في تعليق جديد وهنبعت لك الكود.")
    elif c.dm_status != "sent":
        public_text = ""
    if public_text and c.dm_status != "failed" and not c.reply_external_id:
        try:
            c.reply_external_id = _reply(client, c, conn, token, public_text, pub)
            c.reply_text, c.replied_at = public_text, now
        except Exception as exc:  # noqa: BLE001
            errors.append(explain(exc))
    c.error = " — ".join(errors) or None
    c.status = "sent" if (c.dm_status == "sent" or c.replied_at) else ("failed" if errors else "ignored")
    session.commit()
    return True


def retry_rule(session: Session, c: SocialComment, client=None, now: datetime | None = None) -> bool:
    """Send a rule's message again after it failed (e.g. the code server was not set yet). Same code if one was
    already issued. False when the comment is not a failed rule message."""
    if c.dm_status != "failed" or not c.dm_rule_id:
        return False
    return apply_rules(session, c, client, now)


# ---------- the standing call to action as the page's comment on every post ----------
def backfill_cta(session: Session, project_id: uuid.UUID | None = None, client=None, now: datetime | None = None,
                 limit: int | None = None) -> dict:
    """Add the brand's standing call to action as the page's own comment on every published post that does not
    have it yet, new and old (only where the brand switched this on). A few posts per run, newest first, so a new
    post gets it within one run and Meta does not see a burst; those posts are then watched for «تجربة»
    comments (sync)."""
    from app.content import voice
    from app.models import Project

    now = now or utcnow()
    client = _client(client)
    limit = settings.cta_backfill_per_run if limit is None else limit
    done, failed, left = 0, 0, 0
    pids = [project_id] if project_id else list(session.scalars(select(Project.id)))
    for pid in pids:
        charter = voice.standing(session.get(Project, pid))
        if not charter or not charter.cta_backfill:
            continue
        todo = list(session.scalars(select(Publication).where(
            Publication.project_id == pid, Publication.status == "published",
            Publication.platform.in_(META_PLATFORMS), Publication.external_id.is_not(None),
            Publication.cta_comment_id.is_(None))
            .order_by(Publication.published_at.desc())))
        for pub in todo:
            if done + failed >= limit:
                left += 1
                continue
            conn = _active(session, pid, pub.platform)
            if conn is None:
                left += 1
                continue
            try:
                cid = client.comment_on_post(pub.platform, pub.external_id, decrypt(conn.token_enc),
                                             charter.standing_cta.strip())
            except Exception as exc:  # noqa: BLE001
                failed += 1
                conn.comments_error = explain(exc)
                code = getattr(exc, "code", None)
                if code in PERMISSION_CODES or code == 190:
                    session.commit()
                    left += len(todo)  # the account cannot comment: stop until it is fixed
                    break
                pub.cta_comment_id = "-"  # this post refuses comments (deleted, comments off): not tried again
                session.commit()
                continue
            pub.cta_comment_id, pub.cta_commented_at = cid or "-", now
            done += 1
            session.commit()
    return {"commented": done, "failed": failed, "left": left}


def backfill_state(session: Session, project_id: uuid.UUID) -> dict:
    from app.content import voice
    from app.models import Project

    charter = voice.standing(session.get(Project, project_id))
    if not charter:
        return {"on": False, "done": 0, "left": 0}
    base = select(func.count()).select_from(Publication).where(
        Publication.project_id == project_id, Publication.status == "published",
        Publication.platform.in_(META_PLATFORMS), Publication.external_id.is_not(None))
    return {"on": charter.cta_backfill,
            "done": session.scalar(base.where(Publication.cta_commented_at.is_not(None))) or 0,
            "left": session.scalar(base.where(Publication.cta_comment_id.is_(None))) or 0}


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
        pub = session.get(Publication, c.publication_id) if c.publication_id else None
        c.reply_external_id = _reply(client, c, conn, _token(session, conn), text, pub)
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
            "handled_by": c.handled_by, "dm_status": c.dm_status, "error": c.error, "trial_code": c.trial_code,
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
            "polling_minutes": settings.comments_poll_minutes, "cta_backfill": backfill_state(session, project_id)}


def run_all(session: Session, client=None, llm=None) -> dict:
    """The worker's step: add the standing call to action to a few older posts, read comments for every project,
    then draft answers where the AI is available."""
    try:
        cta = backfill_cta(session, client=client)
    except Exception:  # noqa: BLE001 - reading comments must still run
        session.rollback()
        log.exception("comments: call-to-action backfill failed")
        cta = {}
    res = sync(session, client=client) | {"cta_comments": cta.get("commented", 0)}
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
