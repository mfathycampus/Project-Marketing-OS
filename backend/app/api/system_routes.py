"""System status for the admin: one page that answers "is everything all right?"."""
import json
import os
import shutil
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import heartbeat
from app.ai.costs import budget_of, month_cost
from app.config import _BACKEND, settings
from app.db import get_session
from app.models import (CampaignJob, DesignJob, ErrorEvent, Project, Publication)

router = APIRouter()
_STARTED = time.time()
BACKUP_STATUS = Path(settings.storage_dir).resolve().parent / "backup-status.json"


def _version() -> str:
    f = _BACKEND.parent / "VERSION"
    return f.read_text(encoding="utf-8").strip() if f.is_file() else "dev"


def _backup() -> dict:
    try:
        data = json.loads(BACKUP_STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"known": False}
    at = datetime.fromisoformat(data["at"])
    age_h = round((datetime.now(timezone.utc) - at).total_seconds() / 3600, 1)
    return {"known": True, **data, "age_hours": age_h, "ok": age_h <= 30 and data.get("offsite") != "failed"}


def _disk() -> dict:
    out = {}
    try:
        du = shutil.disk_usage(settings.storage_dir if os.path.isdir(settings.storage_dir) else ".")
        out = {"free_gb": round(du.free / 1e9, 1), "total_gb": round(du.total / 1e9, 1),
               "free_pct": round(100 * du.free / du.total, 1)}
    except OSError:
        pass
    db_path = settings.database_url.removeprefix("sqlite:///")
    if settings.database_url.startswith("sqlite") and os.path.isfile(db_path):
        out["db_mb"] = round(os.path.getsize(db_path) / 1e6, 1)
    return out


@router.get("/system/status")
def system_status(session: Session = Depends(get_session)):
    now = datetime.now(timezone.utc)
    workers = heartbeat.snapshot_db() if settings.workers_external else heartbeat.snapshot()
    day_ago = now - timedelta(hours=24)
    count = lambda q: session.scalar(select(func.count()).select_from(q.subquery())) or 0  # noqa: E731
    queues = {
        "designs_pending": count(select(DesignJob.id).where(DesignJob.status.in_(("pending", "processing")))),
        "campaigns_pending": count(select(CampaignJob.id).where(CampaignJob.status.in_(("pending", "processing")))),
        "scheduled_next_24h": count(select(Publication.id).where(Publication.status == "scheduled",
                                                                 Publication.scheduled_at <= now + timedelta(hours=24))),
        "published_last_24h": count(select(Publication.id).where(Publication.status == "published",
                                                                 Publication.published_at >= day_ago)),
        "failed_last_24h": count(select(Publication.id).where(Publication.status == "failed",
                                                              Publication.updated_at >= day_ago)),
        "needs_attention": count(select(Publication.id).where(Publication.status.in_(("needs_check", "failed")))),
    }
    try:
        from app.studio.service import get_studio
        queues["studio_queued"] = sum(1 for v in get_studio().list() if v["status"] in ("queued", "rendering"))
    except Exception:  # noqa: BLE001
        queues["studio_queued"] = None
    projects = [{"id": str(p.id), "name": p.name, "status": p.status, "ai_cost_month": month_cost(session, p.id),
                 "ai_budget": budget_of(session, p.id), "own_budget": p.ai_budget_usd is not None}
                for p in session.scalars(select(Project).order_by(Project.created_at))]
    errors = [{"id": str(e.id), "source": e.source, "message": e.message, "count": e.count,
               "first_at": e.first_at.isoformat(), "last_at": e.last_at.isoformat(), "request_id": e.request_id}
              for e in session.scalars(select(ErrorEvent).order_by(ErrorEvent.last_at.desc()).limit(30))]
    recent_errors = sum(1 for e in errors
                        if datetime.fromisoformat(e["last_at"]).replace(tzinfo=timezone.utc) >= day_ago)
    return {
        "version": _version(), "uptime_hours": round((time.time() - _STARTED) / 3600, 1),
        "workers": workers, "workers_ok": all(w.get("ok") for w in workers.values()) if workers else not settings.worker_enabled,
        "mode": "external" if settings.workers_external else "inline",
        "queues": queues, "disk": _disk(), "backup": _backup(),
        "ai": {"month_total": month_cost(session), "default_budget": settings.ai_monthly_budget_usd, "projects": projects},
        "errors": errors, "errors_last_24h": recent_errors,
        "notifications": {"telegram": bool(settings.telegram_bot_token and settings.telegram_chat_id),
                          "webhook": bool(settings.alert_webhook_url)},
    }


@router.get("/system/errors/{error_id}")
def error_detail(error_id: uuid.UUID, session: Session = Depends(get_session)):
    e = session.get(ErrorEvent, error_id)
    if e is None:
        raise HTTPException(404, "not found")
    return {"source": e.source, "message": e.message, "detail": e.detail, "count": e.count,
            "first_at": e.first_at.isoformat(), "last_at": e.last_at.isoformat(), "request_id": e.request_id}


@router.delete("/system/errors", status_code=204)
def clear_errors(session: Session = Depends(get_session)):
    """After fixing: start counting from zero."""
    session.query(ErrorEvent).delete()
    session.commit()


class BudgetIn(BaseModel):
    ai_budget_usd: float | None = Field(default=None, ge=0, le=10000)  # None = the default; 0 = no cap


@router.put("/system/projects/{project_id}/ai-budget")
def set_budget(project_id: uuid.UUID, body: BudgetIn, session: Session = Depends(get_session)):
    p = session.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "project not found")
    p.ai_budget_usd = body.ai_budget_usd
    session.commit()
    return {"ai_budget": budget_of(session, p.id), "ai_cost_month": month_cost(session, p.id)}
