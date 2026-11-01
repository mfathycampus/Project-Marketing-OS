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
from app.models import PerformanceAlert, Project, Publication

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
    if settings.alert_webhook_url:
        for alert in created:
            try:
                response = httpx.post(settings.alert_webhook_url, json={"text": f"{alert.title}: {alert.reason}", "alert": _payload(alert)}, timeout=5)
                response.raise_for_status()
                alert.delivered_at = utcnow()
                session.commit()
            except Exception:  # noqa: BLE001 - webhook failure must not stop publishing
                log.exception("alert webhook failed for %s", alert.id)
    return created


def monitor_all(session: Session) -> int:
    total = 0
    for project_id in session.scalars(select(Project.id)).all():
        total += len(sync_project(session, project_id))
    return total


def list_alerts(session: Session, project_id: uuid.UUID, unread_only: bool = False) -> list[dict]:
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
