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
FREE_CODE_DAYS = 365  # the free plan's code lasts a year; never the old 7-day trial length
_LRI, _PDI = "\u2066", "\u2069"  # left-to-right isolate … pop: keeps a Latin code in order inside Arabic text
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


def effective_days(days: int | None, tier: str | None) -> int:
    """How long an issued code lasts. A free-plan code is always 365 days, whatever an old rule
    saved (rules made before the free plan still say 7); a trial code keeps its chosen length."""
    if (tier or "free") not in TIERS or (tier or "free") == "free":
        return FREE_CODE_DAYS
    return min(366, max(1, int(days or FREE_CODE_DAYS)))


def render_message(message: str, code: str) -> str:
    """The rule's message with {code} replaced by the code on its own line, direction-isolated.

    Inline in an Arabic (RTL) sentence the code's hyphen-separated groups render in the wrong
    order, so wherever the owner put {code} — including old templates like «كودك: {code} حمّل…» —
    the code ends up alone on a line between LRI/PDI marks, and the rest of the message (the
    Arabic wording and the download link) is kept as written."""
    isolated = f"{_LRI}{code}{_PDI}"
    parts = (message or "").split(PLACEHOLDER)
    if len(parts) == 1:
        return message
    out = parts[0]
    for part in parts[1:]:
        if out and not out.endswith("\n"):
            out = out.rstrip(" \t") + "\n"
        out += isolated
        if part[:1] in ".,!?،؛":  # sentence punctuation stays with the sentence, after the code line
            out += part[0]
            part = part[1:]
        if part.startswith("\n"):
            out += part
        elif part.strip():
            out += "\n" + part.lstrip(" \t")
        else:
            out += part
    return out


def issue(server: str, admin_key: str, days: int = 365, note: str = "", http: httpx.Client | None = None,
          tier: str = "free", request_id: str = "") -> str:
    """One new code (one device, `days` days from activation) of the given tier from the activation server."""
    admin_key = (admin_key or "").strip()
    if not (server or "").strip() or not admin_key:
        raise TrialCodeError("خادم أكواد التجربة غير مضبوط في القاعدة: أدخل عنوانه ورمز الإدارة")
    server = validate_server(server)
    tier = tier if tier in TIERS else "free"
    days = effective_days(days, tier)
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
