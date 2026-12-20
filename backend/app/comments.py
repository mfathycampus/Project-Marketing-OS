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

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import trial_codes, whatsapp_codes
from app.ai.orchestrator import normalize_ar
from app.config import settings
from app.db import utcnow
from app.designs.canva.crypto import decrypt, encrypt
from app.models import (CommentRule, ContentItem, Publication, SocialComment, SocialConnection,
                        WhatsappCodeClaim)

log = logging.getLogger("comments")
PLATFORMS = ("facebook", "instagram")
PRIVATE_REPLY_DAYS = 7
DRAFT_BATCH = 20
WAITING = ("new", "draft", "failed")
ASK_WHATSAPP = ("أهلًا بيك في معين! عشان نبعتلك كود الخطة المجانية (30 دقيقة كل شهر) "
                "ابعت هنا رقم الواتساب بتاعك بصيغة دولية، مثال: +9665xxxxxxxx\n"
                "هنبعت الكود على الرقم ده، وكل رقم له كود واحد.")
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
    recent = now - timedelta(days=settings.comments_days)
    # older posts are read too once they got the standing call-to-action comment ("write تجربة"), less often
    q = select(Publication).where(Publication.status == "published", Publication.platform.in_(PLATFORMS),
                                  Publication.external_id.is_not(None),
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
        pub.comments_checked_at = now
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


def _codes_today(session: Session, project_id, now: datetime) -> int:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return session.scalar(select(func.count()).select_from(SocialComment).where(
        SocialComment.project_id == project_id, SocialComment.trial_code.is_not(None),
        SocialComment.code_issued_at >= day)) or 0


def _issue_code(session: Session, rule: CommentRule, c: SocialComment, now: datetime,
                http=None, where: str = "رسالة خاصة") -> str:
    """One new code for this comment (kept on it, so a retry reuses it). Daily cap per
    project; the owner is notified after every issuance (never with the code itself)."""
    if c.trial_code:
        return c.trial_code
    cap = settings.code_daily_cap
    if cap <= 0 or _codes_today(session, c.project_id, now) >= cap:
        raise trial_codes.TrialCodeError(
            f"وصلنا حد أكواد اليوم ({cap})، هيتبعت الكود بكرة أو راجع الإعدادات")
    key = decrypt(rule.code_key_enc) if rule.code_key_enc else ""
    c.trial_code = trial_codes.issue(rule.code_server, key, rule.code_days or 365,
                                     note=f"{c.platform} · {c.author_name}"[:120], http=http,
                                     tier=rule.code_tier or "free",
                                     request_id=f"mos-{c.id}")
    c.code_issued_at = now
    session.commit()
    try:
        from app import notify
        notify.send(f"🎟️ اتصدر كود خطة مجانية جديد لطالب «تجربة» على {c.platform} "
                    f"({c.author_name or 'بدون اسم'}) — {_codes_today(session, c.project_id, now)}/{cap} النهاردة. "
                    f"الكود اتبعت له على {where}.",
                    link=f"/ui/#/p/{c.project_id}/comments")
    except Exception:  # noqa: BLE001 - a failed notice must not undo the issuance
        log.exception("code issuance notice failed")
    return c.trial_code


def _message(session: Session, rule: CommentRule, c: SocialComment, http=None,
             now: datetime | None = None) -> str:
    """The rule's private message; {code} becomes one new free-plan code for this person.
    With require_whatsapp no code is issued yet: the DM asks for a WhatsApp number and
    process_whatsapp_replies() finishes the job when the person answers."""
    if not trial_codes.wants_code(rule.message):
        return rule.message
    if rule.require_whatsapp and not c.trial_code:
        c.whatsapp_status = "awaiting"
        return ASK_WHATSAPP
    _issue_code(session, rule, c, now or utcnow(), http)
    return rule.message.replace(trial_codes.PLACEHOLDER, c.trial_code)


# ---------- WhatsApp-bound codes ----------
def _dm_back(session: Session, c: SocialComment, client, text: str) -> None:
    """Best-effort Messenger/Instagram follow-up inside Meta's 24h window."""
    page_id = _page_id(session, c.project_id)
    conn = _active(session, c.project_id, c.platform)
    if not (page_id and conn and c.author_id):
        return
    try:
        client.send_message(page_id, decrypt(conn.token_enc), c.author_id, text)
    except Exception:  # noqa: BLE001 - the WhatsApp code is the deliverable, not this note
        log.exception("whatsapp follow-up DM failed")


def complete_whatsapp(session: Session, c: SocialComment, number: str, client=None,
                      now: datetime | None = None, code_http=None, wa_http=None) -> str:
    """Record the number, refuse a second code for it, issue and WhatsApp the code.
    Returns sent | duplicate | failed. Safe to retry: same claim, same code."""
    now = now or utcnow()
    client = _client(client)
    rule = session.get(CommentRule, c.dm_rule_id) if c.dm_rule_id else None
    if rule is None:
        c.whatsapp_status, c.error = "failed", "قاعدة الكود اتحذفت"
        session.commit()
        return "failed"
    c.whatsapp_hash = whatsapp_codes.phone_hash(number)
    c.whatsapp_enc = encrypt(number)
    claim = session.scalar(select(WhatsappCodeClaim).where(
        WhatsappCodeClaim.project_id == c.project_id,
        WhatsappCodeClaim.phone_hash == c.whatsapp_hash))
    if claim is not None and claim.comment_id != c.id:
        c.whatsapp_status = "duplicate"
        c.error = "رقم الواتساب ده أخد كود خطة مجانية قبل كده"
        session.commit()
        _dm_back(session, c, client,
                 "الرقم ده مسجّل عندنا وأخد كود الخطة المجانية قبل كده، فمش هنقدر نبعت كود تاني لنفس الرقم. "
                 "لو الكود ضاع منك كلّمنا وهنساعدك.")
        return "duplicate"
    if not whatsapp_codes.configured() and not c.trial_code:
        c.whatsapp_status = "failed"
        c.error = ("واتساب غير مضبوط في Marketing OS (WHATSAPP_PHONE_NUMBER_ID / "
                   "WHATSAPP_ACCESS_TOKEN): الرقم اتسجّل والكود ما اتصدرش لحد ما يتضبط")
        session.commit()
        return "failed"
    if claim is None:
        claim = WhatsappCodeClaim(project_id=c.project_id, phone_hash=c.whatsapp_hash, comment_id=c.id)
        session.add(claim)
        try:
            session.commit()
        except Exception:  # noqa: BLE001 - unique race: another account claimed it first
            session.rollback()
            return complete_whatsapp(session, c, number, client, now, code_http, wa_http)
    try:
        code = _issue_code(session, rule, c, now, code_http, where=f"واتساب …{number[-3:]}")
        claim.code = code
        session.commit()
        whatsapp_codes.send_code(number, code, http=wa_http)
    except (trial_codes.TrialCodeError, whatsapp_codes.WhatsAppError) as exc:
        c.whatsapp_status, c.error = "failed", str(exc)
        session.commit()
        return "failed"
    c.whatsapp_status, c.error, c.status = "sent", None, "sent"
    session.commit()
    _dm_back(session, c, client, "تمام! بعتنا كود الخطة المجانية على رقم الواتساب بتاعك 📩")
    return "sent"


def process_whatsapp_replies(session: Session, client=None, now: datetime | None = None,
                             code_http=None, wa_http=None) -> dict:
    """Read Page conversations for people we asked for a WhatsApp number, and finish
    their code. Also retries failed WhatsApp sends whose number is already recorded."""
    now = now or utcnow()
    client = _client(client)
    pending = list(session.scalars(select(SocialComment).where(
        SocialComment.whatsapp_status.in_(("awaiting", "failed")),
        SocialComment.dm_status == "sent").order_by(SocialComment.commented_at)))
    done = {"sent": 0, "duplicate": 0, "failed": 0, "waiting": 0}
    threads: dict[tuple, list] = {}
    for c in pending:
        if c.whatsapp_enc and c.whatsapp_status == "failed":
            number = decrypt(c.whatsapp_enc)
            done[complete_whatsapp(session, c, number, client, now, code_http, wa_http)] += 1
            continue
        key = (c.project_id, c.platform)
        if key not in threads:
            page_id = _page_id(session, c.project_id)
            conn = _active(session, c.project_id, c.platform)
            try:
                threads[key] = (client.conversations(page_id, decrypt(conn.token_enc), c.platform)
                                if page_id and conn else [])
            except Exception as exc:  # noqa: BLE001 - one inbox must not stop the rest
                log.warning("conversations read failed: %s", explain(exc))
                threads[key] = []
        number = None
        for conv in threads[key]:
            parts = conv.get("participants") or []
            mine = any((c.author_id and p["id"] == c.author_id) or
                       (c.author_name and p["name"].lower() == c.author_name.strip().lower())
                       for p in parts)
            if not mine:
                continue
            for m in conv.get("messages") or []:  # newest first from Meta
                if c.author_id and m["from_id"] != c.author_id:
                    continue
                number = whatsapp_codes.normalize_phone(m["text"], settings.whatsapp_default_country)
                if number:
                    break
            if number:
                break
        if not number:
            done["waiting"] += 1
            continue
        done[complete_whatsapp(session, c, number, client, now, code_http, wa_http)] += 1
    return done


def apply_rules(session: Session, c: SocialComment, client=None, now: datetime | None = None,
                code_http=None) -> bool:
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
    same_person = []
    if c.author_id:
        same_person.append(SocialComment.author_id == c.author_id)
    if (c.author_name or "").strip():
        same_person.append(func.lower(SocialComment.author_name) == c.author_name.strip().lower())
    again = same_person and session.scalar(select(SocialComment.id).where(
        SocialComment.project_id == c.project_id, SocialComment.dm_rule_id == rule.id,
        or_(*same_person), SocialComment.dm_status == "sent", SocialComment.id != c.id).limit(1))
    old = _aware(c.commented_at) and now - _aware(c.commented_at) > timedelta(days=PRIVATE_REPLY_DAYS)
    page_id = _page_id(session, c.project_id)
    errors = []
    if again or old or not page_id:
        c.dm_status = "skipped"
        if not page_id:
            errors.append("لا توجد صفحة فيسبوك مربوطة لإرسال الرسالة")
    else:
        try:
            client.private_reply(page_id, token, c.external_id, _message(session, rule, c, code_http, now))
            c.dm_status = "sent"
            rule.sent_count = (rule.sent_count or 0) + 1
        except trial_codes.TrialCodeError as exc:
            c.dm_status = "failed"
            errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001
            c.dm_status = "failed"
            errors.append(explain(exc, "dm"))
    # "we sent you a message" is only said when the message went (or went before, to the same person)
    if rule.public_reply.strip() and c.dm_status != "failed" and not c.reply_external_id:
        try:
            c.reply_external_id = client.reply_comment(c.platform, c.external_id, token, rule.public_reply.strip())
            c.reply_text, c.replied_at = rule.public_reply.strip(), now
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
            Publication.platform.in_(PLATFORMS), Publication.external_id.is_not(None),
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
        Publication.platform.in_(PLATFORMS), Publication.external_id.is_not(None))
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
            "handled_by": c.handled_by, "dm_status": c.dm_status, "error": c.error, "trial_code": c.trial_code,
            "whatsapp_status": c.whatsapp_status,
            "whatsapp_masked": ("…" + decrypt(c.whatsapp_enc)[-3:]) if c.whatsapp_enc else None,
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
    try:
        res["whatsapp"] = process_whatsapp_replies(session, client=client)
    except Exception:  # noqa: BLE001 - drafting answers must still run
        session.rollback()
        log.exception("whatsapp code replies failed")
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
