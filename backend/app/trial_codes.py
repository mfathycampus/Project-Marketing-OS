"""Trial activation codes for "write «تجربة» in a comment and I'll send you a code".

The app's own activation server (Moeen: a Cloudflare Worker with an /admin page) stores codes and binds each one
to the first device that activates it. It does not issue or send codes by itself, so for a comment rule whose
message has {code}, Marketing OS asks it for one new code per person (POST /admin/codes with the server's admin
token) and sends it in the private reply.
"""
import httpx
from urllib.parse import urlparse

from app.config import settings

PLACEHOLDER = "{code}"
# trial: full app for `days` days. free: Moeen's free plan (30 managed minutes a month, watermark); the server
# sets its minutes, device count and wallet itself for tier "free".
TIERS = ("trial", "free")


class TrialCodeError(RuntimeError):
    pass


def validate_server(server: str) -> str:
    """Only allowlisted https hosts may receive the issuance key (a reviewer must not point it at their own
    server and harvest the token). Override with CODE_SERVER_ALLOWLIST."""
    server = (server or "").strip().rstrip("/")
    u = urlparse(server)
    allowed = {h.strip().lower() for h in settings.code_server_allowlist.split(",") if h.strip()}
    if u.scheme != "https" or (u.hostname or "").lower() not in allowed or u.username or u.password:
        raise TrialCodeError("عنوان خادم الأكواد غير مسموح: يجب أن يكون https على نطاق في CODE_SERVER_ALLOWLIST")
    return server


def wants_code(message: str) -> bool:
    return PLACEHOLDER in (message or "")


def issue(server: str, admin_key: str, days: int = 365, note: str = "", http: httpx.Client | None = None,
          tier: str = "free", request_id: str = "") -> str:
    """One new code (one device, `days` days from activation) of the given tier from the activation server."""
    admin_key = (admin_key or "").strip()
    if not (server or "").strip() or not admin_key:
        raise TrialCodeError("خادم أكواد التجربة غير مضبوط في القاعدة: أدخل عنوانه ورمز الإدارة")
    server = validate_server(server)
    days = min(366, max(1, int(days or 365)))
    tier = tier if tier in TIERS else "free"
    body = {"count": 1, "days": days, "max_days": days, "tier": tier, "max_devices": 1,
            "plan": f"تجربة · {days} أيام" if tier == "trial" else f"مجاني · 30 دقيقة شهريًا · {days} يومًا",
            "note": (note or "تعليق «تجربة»")[:120], "request_id": (request_id or "")[:128]}
    if tier == "free":
        body["managed"] = True
    client = http or httpx.Client(timeout=20)
    try:
        r = client.post(f"{server}/admin/codes", json=body, headers={"authorization": f"Bearer {admin_key}"})
    except httpx.HTTPError as exc:
        raise TrialCodeError(f"تعذّر الوصول إلى خادم الأكواد: {exc}"[:300]) from exc
    finally:
        if http is None:
            client.close()
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code == 401:
        raise TrialCodeError("خادم الأكواد رفض رمز الإصدار: أعد إدخاله في القاعدة")
    if r.status_code >= 400 or not data.get("codes"):
        raise TrialCodeError(f"خادم الأكواد رفض الطلب ({r.status_code}): {data.get('error') or r.text[:150]}")
    return str(data["codes"][0])
