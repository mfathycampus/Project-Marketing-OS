"""Catch publishing problems before they cost a day:
- accounts: every day, check each connected account still works, and warn 7 days before a LinkedIn token expires;
- due soon: every few minutes, re-run the pre-flight on posts due in the next 2 hours and warn if one would fail.
Each warning is an alert in the app and a Telegram/webhook notice, sent once."""
import logging
import uuid
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notify
from app.models import ContentItem, PerformanceAlert, Project, Publication, SocialConnection
from app.publishing.preflight import PLATFORM_AR, check

log = logging.getLogger("publish-monitor")
EXPIRY_WARNING = timedelta(days=7)
DUE_WINDOW = timedelta(hours=2)


def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def raise_alert(session: Session, project_id: uuid.UUID, fingerprint: str, severity: str, type_: str, title: str,
                reason: str, action: str, link: str = "publish") -> bool:
    if session.scalar(select(PerformanceAlert.id).where(PerformanceAlert.project_id == project_id,
                                                        PerformanceAlert.fingerprint == fingerprint)):
        return False
    project = session.get(Project, project_id)
    alert = PerformanceAlert(project_id=project_id, fingerprint=fingerprint, severity=severity, type=type_,
                             title=title, reason=reason, action=action, data={})
    session.add(alert)
    session.commit()
    if notify.send(f"{project.name if project else ''}: {title}\n{reason}\n{action}", link=f"/ui/#/p/{project_id}/{link}"):
        alert.delivered_at = datetime.now(timezone.utc)
        session.commit()
    return True


def check_accounts(session: Session, meta_client=None, now: datetime | None = None) -> dict:
    from app.designs.canva.crypto import decrypt
    from app.social.meta import AUTH_CODES, MetaClient, MetaError

    now = now or datetime.now(timezone.utc)
    out = {"checked": 0, "expired": 0, "expiring": 0}
    for conn in session.scalars(select(SocialConnection).where(SocialConnection.status == "active")).all():
        name = PLATFORM_AR.get(conn.platform, conn.platform)
        out["checked"] += 1
        exp = _aware(conn.expires_at)
        if exp is not None and exp <= now:
            conn.status, conn.last_error = "expired", "انتهت صلاحية الربط"
            session.commit()
            out["expired"] += 1
            raise_alert(session, conn.project_id, f"account-expired:{conn.id}:{exp.date()}", "high", "account_expired",
                        f"انتهى ربط {name}", f"حساب {conn.account_name} لم يعد مربوطًا؛ منشوراته ستتحول للنشر اليدوي.",
                        "أعد الربط من صفحة النشر (المدير).")
            continue
        if exp is not None and exp - now <= EXPIRY_WARNING:
            out["expiring"] += 1
            raise_alert(session, conn.project_id, f"account-expiring:{conn.id}:{exp.date()}", "medium", "account_expiring",
                        f"ربط {name} ينتهي يوم {exp.date().isoformat()}",
                        f"حساب {conn.account_name}: بعد هذا التاريخ تتحول منشوراته للنشر اليدوي.",
                        "أعد الربط من صفحة النشر قبل التاريخ (المدير).")
        if conn.platform in ("facebook", "instagram"):
            try:
                (meta_client or MetaClient()).check_token(decrypt(conn.token_enc))
            except MetaError as exc:
                if exc.code in AUTH_CODES:
                    conn.status, conn.last_error = "expired", f"({exc.code}) {exc}"[:500]
                    session.commit()
                    out["expired"] += 1
                    raise_alert(session, conn.project_id, f"account-expired:{conn.id}:{now.date()}", "high",
                                "account_expired", f"ربط {name} لم يعد يعمل",
                                f"رفضت Meta صلاحية حساب {conn.account_name} ({exc.code}). يحدث عند تغيير كلمة المرور أو سحب الصلاحية.",
                                "أعد الربط من صفحة النشر (المدير).")
            except httpx.HTTPError as exc:  # network trouble is not a broken account
                log.warning("account check for %s failed: %s", conn.id, exc)
    return out


def check_due_soon(session: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    warned = 0
    pubs = session.scalars(select(Publication).where(
        Publication.status == "scheduled", Publication.scheduled_at <= now + DUE_WINDOW)).all()
    for pub in pubs:
        item = session.get(ContentItem, pub.content_item_id)
        if item is None:
            continue
        result = check(session, item, pub.platform, _aware(pub.scheduled_at))
        if result["errors"]:
            when = _aware(pub.scheduled_at).strftime("%H:%M UTC")
            if raise_alert(session, pub.project_id, f"publish-risk:{pub.id}", "high", "publish_risk",
                           f"منشور «{item.headline[:40]}» على {PLATFORM_AR.get(pub.platform, pub.platform)} سيفشل",
                           f"موعده {when}: " + "؛ ".join(result["errors"]),
                           "أصلح السبب الآن أو غيّر الموعد من صفحة النشر."):
                warned += 1
    return warned
