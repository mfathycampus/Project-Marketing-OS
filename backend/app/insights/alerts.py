"""Persistent smart alerts and safe scheduling response."""
import logging
import uuid
from datetime import timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import utcnow
from app.insights.metrics import performance_alerts
from app.models import ContentItem, PerformanceAlert, Project, Publication

log = logging.getLogger("performance-alerts")


def _payload(alert: PerformanceAlert) -> dict:
    return {"id": str(alert.id), "project_id": str(alert.project_id), "severity": alert.severity,
            "type": alert.type, "title": alert.title, "reason": alert.reason, "action": alert.action,
            "detected_at": alert.detected_at.isoformat(), "rescheduled_count": alert.rescheduled_count}


def _reschedule_future(session: Session, project_id: uuid.UUID) -> int:
    """Move only future scheduled posts by one day; published/in-flight posts are untouched."""
    now = utcnow()
    pubs = session.scalars(select(Publication).where(
        Publication.project_id == project_id, Publication.status == "scheduled", Publication.scheduled_at > now
    )).all()
    for pub in pubs:
        pub.scheduled_at = pub.scheduled_at + timedelta(days=1)
    return len(pubs)


def sync_project(session: Session, project_id: uuid.UUID) -> list[PerformanceAlert]:
    created = []
    today = utcnow().date().isoformat()
    for item in performance_alerts(session, project_id):
        fingerprint = f"{item['type']}:{today}"
        exists = session.scalar(select(PerformanceAlert).where(
            PerformanceAlert.project_id == project_id, PerformanceAlert.fingerprint == fingerprint
        ))
        if exists:
            continue
        rescheduled = 0
        if item["type"] == "engagement_drop" and settings.auto_reschedule_on_alert:
            rescheduled = _reschedule_future(session, project_id)
            item["action"] += f" تم نقل {rescheduled} منشور مستقبليًا 24 ساعة." if rescheduled else " لا توجد منشورات مستقبلية قابلة للنقل."
        alert = PerformanceAlert(project_id=project_id, fingerprint=fingerprint, severity=item["severity"],
                                 type=item["type"], title=item["title"], reason=item["reason"],
                                 action=item["action"], data=item, rescheduled_count=rescheduled)
        session.add(alert)
        created.append(alert)
    session.commit()
    from app import notify

    if notify.enabled():
        project = session.get(Project, project_id)
        for alert in created:
            if notify.send(f"{project.name if project else ''}: {alert.title}\n{alert.reason}\n{alert.action}",
                           link=f"/ui/#/p/{project_id}/results"):
                alert.delivered_at = utcnow()
        session.commit()
    return created


def monitor_all(session: Session) -> int:
    total = 0
    for project_id in session.scalars(select(Project.id)).all():
        total += len(sync_project(session, project_id))
    return total


def resolve_claude_voice_alerts(session: Session, project_id: uuid.UUID) -> int:
    """Close «waiting for Muse voice» alerts whose video no longer waits.

    The alert was created once and never resolved, so it stayed as a false
    banner after the voice was attached, rendered, approved and scheduled.
    Reconciled on read (covers alerts already live) and on voice attach."""
    from app import voice_studio

    stale = session.scalars(select(PerformanceAlert).where(
        PerformanceAlert.project_id == project_id, PerformanceAlert.type == "claude_voice_needed",
        PerformanceAlert.read_at.is_(None))).all()
    closed = 0
    for alert in stale:
        item_id = (alert.fingerprint or "").removeprefix("claude-voice:")
        try:
            item = session.get(ContentItem, uuid.UUID(item_id))
        except ValueError:
            item = None
        if item is None or not voice_studio.needs_claude_voice(session, item):
            alert.read_at = utcnow()
            closed += 1
    if closed:
        session.commit()
    return closed


def list_alerts(session: Session, project_id: uuid.UUID, unread_only: bool = False) -> list[dict]:
    resolve_claude_voice_alerts(session, project_id)
    q = select(PerformanceAlert).where(PerformanceAlert.project_id == project_id).order_by(PerformanceAlert.detected_at.desc())
    if unread_only:
        q = q.where(PerformanceAlert.read_at.is_(None))
    return [_payload(a) | {"read_at": a.read_at.isoformat() if a.read_at else None,
                           "delivered_at": a.delivered_at.isoformat() if a.delivered_at else None} for a in session.scalars(q).all()]


def mark_read(session: Session, project_id: uuid.UUID, alert_id: uuid.UUID) -> dict:
    alert = session.scalar(select(PerformanceAlert).where(PerformanceAlert.id == alert_id,
                                                            PerformanceAlert.project_id == project_id))
    if alert is None:
        raise LookupError("alert not found")
    alert.read_at = utcnow()
    session.commit()
    return _payload(alert) | {"read_at": alert.read_at.isoformat()}
