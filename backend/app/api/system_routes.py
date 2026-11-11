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

from app import heartbeat, notify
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
    out = {"known": True, **data, "age_hours": age_h, "ok": age_h <= 30 and data.get("offsite") != "failed"}
    if data.get("offsite") == "failed":
        out["hint"] = backup_hint(data.get("error") or "", data.get("remote") or "gdrive")
    return out


def backup_hint(error: str, remote: str = "gdrive") -> dict:
    """What the off-site failure means, what to do, and the command to run on the server (shown left-to-right)."""
    e = error.lower()
    setup, retry = "sudo /opt/marketing-os/deploy/offsite-setup.sh", "sudo /opt/marketing-os/deploy/backup.sh daily"
    if "invalid_grant" in e or "expired" in e or "revoked" in e or "unauthorized" in e or "401" in e:
        return {"why": "إذن Google Drive انتهى أو اتلغى. ده بيحصل لو مشروع Google Cloud بتاعك لسه في وضع Testing (الإذن بيخلص بعد 7 أيام)، أو لو غيّرت كلمة سر Google.",
                "fix": "على السيرفر شغّل الأمر ده، واختار n، وشغّل الأمر اللي يظهرلك على جهازك (rclone authorize ...) والصق النتيجة. ولو مشروع Google Cloud في Testing، خليه «In production» من OAuth consent screen علشان الإذن ما يخلصش تاني. وبعدين جرّب النسخ.",
                "cmd": f"sudo rclone config reconnect {remote}:\n{retry}"}
    if "storagequotaexceeded" in e or "storage quota" in e:
        return {"why": "مساحة Google Drive مليانة.",
                "fix": "فضّي مساحة في Drive، أو قلّل OFFSITE_KEEP_DAYS في ‎/etc/marketing-os/backup.env، وبعدين جرّب النسخ.", "cmd": retry}
    if "ratelimit" in e or "quota" in e or "403" in e or "429" in e:
        return {"why": "Google رفض الطلبات لكثرتها (مفتاح rclone المشترك بيوصل للحد بسرعة).",
                "fix": "اعمل Client ID خاص بيك من Google Cloud (rclone.org/drive/#making-your-own-client-id) وحطّه في إعداد rclone: e (edit) ← اسم الـ remote ← client_id و client_secret.",
                "cmd": f"sudo rclone config\n{retry}"}
    if "didn't find section" in e or "not found in config" in e or "config file" in e:
        return {"why": f"إعداد rclone ({remote}) مش موجود عند المستخدم root.", "fix": "أعد إعداد النسخة الخارجية:", "cmd": setup}
    if "rclone is not installed" in e or "passphrase" in e:
        return {"why": "rclone أو كلمة سر التشفير ناقصين.", "fix": "أعد إعداد النسخة الخارجية:", "cmd": setup}
    if "no answer within" in e or "timeout" in e or "no such host" in e or "dial tcp" in e:
        return {"why": "الاتصال بـ Google Drive كان بطيء أو مقطوع وقت النسخ.", "fix": "غالبًا مؤقت. جرّب دلوقتي:", "cmd": retry}
    return {"why": "السبب مش متسجل (النسخة دي اتعملت قبل التحديث)." if not error else "خطأ من rclone (التفاصيل تحت).",
            "fix": "شغّل النسخ يدويًا، والسبب هيظهر في الشاشة وهنا:", "cmd": retry}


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
def system_status(session: Session = Depends(get_session, scope="function")):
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
        "notifications": {"telegram": all(notify.telegram()),
                          "webhook": bool(settings.alert_webhook_url)},
    }


@router.get("/system/errors/{error_id}")
def error_detail(error_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    e = session.get(ErrorEvent, error_id)
    if e is None:
        raise HTTPException(404, "not found")
    return {"source": e.source, "message": e.message, "detail": e.detail, "count": e.count,
            "first_at": e.first_at.isoformat(), "last_at": e.last_at.isoformat(), "request_id": e.request_id}


@router.delete("/system/errors", status_code=204)
def clear_errors(session: Session = Depends(get_session, scope="function")):
    """After fixing: start counting from zero."""
    session.query(ErrorEvent).delete()
    session.commit()


class BudgetIn(BaseModel):
    ai_budget_usd: float | None = Field(default=None, ge=0, le=10000)  # None = the default; 0 = no cap


@router.put("/system/projects/{project_id}/ai-budget")
def set_budget(project_id: uuid.UUID, body: BudgetIn, session: Session = Depends(get_session, scope="function")):
    p = session.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "project not found")
    p.ai_budget_usd = body.ai_budget_usd
    session.commit()
    return {"ai_budget": budget_of(session, p.id), "ai_cost_month": month_cost(session, p.id)}


# ---------- Telegram notices: set up from this page, no file editing ----------
class TelegramIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    chat_id: str = Field("", max_length=50)


def _clean_token(t: str) -> str:
    return t.strip().strip("\"'").removeprefix("bot").strip()


def _bot(token: str) -> dict:
    from app.notify import tg_call
    try:
        return tg_call(token, "getMe")
    except RuntimeError as exc:
        raise HTTPException(422, f"التوكن غير صحيح أو Telegram رفضه: {exc}")


@router.get("/system/telegram")
def telegram_state():
    from app.notify import telegram
    token, chat = telegram()
    return {"configured": bool(token and chat), "has_token": bool(token), "chat_id": chat}


@router.post("/system/telegram/find")
def telegram_find(body: TelegramIn):
    """Check the token and list the chats that wrote to the bot (send it /start first)."""
    from app.notify import tg_call
    token = _clean_token(body.token)
    me = _bot(token)
    try:
        updates = tg_call(token, "getUpdates", {"limit": 50, "allowed_updates": ["message"]})
    except RuntimeError as exc:  # a webhook set on the bot blocks getUpdates
        raise HTTPException(422, f"تعذّر قراءة رسائل البوت: {exc}")
    chats = {}
    for u in updates or []:
        c = (u.get("message") or u.get("my_chat_member") or {}).get("chat") or {}
        if c.get("id") is not None:
            name = c.get("title") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("username") or ""
            chats[str(c["id"])] = {"id": str(c["id"]), "name": name, "type": c.get("type", "")}
    return {"bot": me.get("username", ""), "chats": list(chats.values())}


@router.post("/system/telegram")
def telegram_save(body: TelegramIn):
    """Send a test message; only if it arrives, save both keys to .env (all processes read them from there)."""
    from app import notify
    from app.setenv import set_key, targets
    token, chat = _clean_token(body.token), body.chat_id.strip()
    if not chat:
        raise HTTPException(422, "اختار المحادثة (ابعت /start للبوت الأول)")
    _bot(token)
    try:
        notify.send_telegram(token, chat, "✅ تنبيهات Marketing OS اشتغلت. هيوصلك هنا أي منشور مستني اعتمادك، أو فشل نشر، أو خطأ في النظام.")
    except RuntimeError as exc:
        raise HTTPException(422, f"الرسالة التجريبية ما وصلتش: {exc}")
    try:
        for name, value in (("TELEGRAM_BOT_TOKEN", token), ("TELEGRAM_CHAT_ID", chat)):
            for path in targets(name):
                set_key(path, name, value)
    except OSError as exc:
        raise HTTPException(500, f"الرسالة وصلت لكن تعذّر حفظ الإعداد في .env: {exc}")
    settings.telegram_bot_token, settings.telegram_chat_id = token, chat
    return {"configured": True, "chat_id": chat}


@router.post("/system/telegram/test")
def telegram_test():
    from app import notify
    token, chat = notify.telegram()
    if not (token and chat):
        raise HTTPException(409, "Telegram غير مُعد")
    try:
        notify.send_telegram(token, chat, "🔔 رسالة تجريبية من Marketing OS")
    except RuntimeError as exc:
        raise HTTPException(422, f"ما وصلتش: {exc}")
    return {"sent": True}
