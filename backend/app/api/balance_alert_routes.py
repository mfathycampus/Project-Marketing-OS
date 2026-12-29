"""Balance-alert webhook: license server -> Marketing OS -> Zoho SMTP email.

Route A (approved 2026-12-27): the code server POSTs here with a secret
header (``x-alert-secret``; only its SHA-256 hex digest is configured as
BALANCE_ALERT_SECRET_HASH, never the raw secret). The recipient is fixed by
server settings (BALANCE_ALERT_RECIPIENT, default hello@getmaeen.com); any
recipient in the request body is ignored, so this endpoint cannot be used
to mail arbitrary addresses. Warn/critical/cap/anomaly alerts are deduped to once per
Riyadh day per kind; test alerts always send so a live check never
reports success without an email leaving. If SMTP is not configured the endpoint fails explicitly
with 503 instead of pretending the alert was sent.
"""
import hashlib
import hmac
import smtplib
import time
from datetime import datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.config import settings

router = APIRouter()

_KINDS = {"balance_warn", "balance_critical", "cap", "cap80", "anomaly", "test"}
_SUBJECTS = {
    "balance_warn": "معين: تنبيه رصيد المعالجة — بلغ حد 10 دولارات",
    "balance_critical": "معين: تنبيه حرج — رصيد المعالجة بلغ حد 5 دولارات",
    "cap": "معين: تنبيه حرج — بلوغ سقف الإنفاق الشهري",
    "cap80": "معين: تنبيه — إنفاق المعالجة بلغ 80٪ من السقف الشهري",
    "anomaly": "معين: تنبيه — استهلاك معالجة غير طبيعي",
    "test": "معين: تنبيه رصيد تجريبي — اختبار الوصول",
}
_last_sent: dict[str, str] = {}  # kind -> dedupe window key (in-memory; single process)


class BalanceAlertIn(BaseModel):
    kind: str = Field(max_length=40)
    text: str = Field(default="", max_length=1000)
    balance_usd: float | None = None
    threshold_usd: float | None = None


def _require_secret(x_alert_secret: str) -> None:
    expected = (settings.balance_alert_secret_hash or "").strip().lower()
    if not expected:
        raise HTTPException(503, "balance alert webhook disabled")
    digest = hashlib.sha256((x_alert_secret or "").encode()).hexdigest()
    if not x_alert_secret or not hmac.compare_digest(digest, expected):
        raise HTTPException(401, "invalid alert secret")


def _window_key(kind: str) -> str:
    if kind == "test":
        return f"test:{int(time.time() // 3600)}"
    return f"{kind}:{datetime.now(ZoneInfo('Asia/Riyadh')).date().isoformat()}"


def _send_email(subject: str, body: str) -> None:
    username = (settings.smtp_username or "").strip()
    password = settings.smtp_password or ""
    if not username or not password:
        raise HTTPException(503, "smtp not configured")
    msg = EmailMessage()
    msg["From"] = (settings.smtp_from or username).strip()
    msg["To"] = settings.balance_alert_recipient
    msg["Subject"] = subject
    msg.set_content(body)
    host = (settings.smtp_host or "smtp.zoho.com").strip()
    port = int(settings.smtp_port or 465)
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
            smtp.login(username, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(username, password)
            smtp.send_message(msg)


@router.post("/webhooks/balance-alert")
def balance_alert(body: BalanceAlertIn,
                  x_alert_secret: str = Header(default="")):
    _require_secret(x_alert_secret)
    if body.kind not in _KINDS:
        raise HTTPException(400, "unknown alert kind")
    key = _window_key(body.kind)
    if body.kind != "test" and _last_sent.get(body.kind) == key:
        return {"ok": True, "kind": body.kind, "deduped": True,
                "recipient": settings.balance_alert_recipient}
    lines = [body.text or _SUBJECTS[body.kind]]
    if body.balance_usd is not None:
        lines.append(f"الرصيد التقريبي: ${body.balance_usd:.2f}")
    if body.threshold_usd is not None:
        lines.append(f"الحد الذي بُلغ: ${body.threshold_usd:.2f}")
    lines.append("اشحن الرصيد قبل توقف المعالجة المُدارة.")
    _send_email(_SUBJECTS[body.kind], "\n".join(lines))
    _last_sent[body.kind] = key
    return {"ok": True, "kind": body.kind, "deduped": False,
            "recipient": settings.balance_alert_recipient}
