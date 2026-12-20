"""WhatsApp binding for free-plan codes.

Flow (opt-in per comment rule, ``require_whatsapp``): a «تجربة» comment gets a private
reply asking for a WhatsApp number; the person answers in the same Messenger/Instagram
thread; Marketing OS polls the Page conversations, records the number (HMAC hash for
dedupe + encrypted copy for sending), refuses a second code for the same number, and
sends the code to that number through the official WhatsApp Cloud API.

Sending to a number that never wrote to the business number is outside WhatsApp's
24-hour customer-service window, so it needs an approved message template
(WHATSAPP_CODE_TEMPLATE, one body parameter: the code). Without the Cloud API
settings nothing is issued: the request stays visibly failed instead of silently
falling back to a DM code, which would defeat the binding.
"""
import hashlib
import hmac
import re

import httpx

from app.config import settings
from app.designs.canva.crypto import derive_key

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
# a phone-looking run: optional +, digits with spaces/dashes/parentheses between
_CANDIDATE = re.compile(r"\+?\d[\d\s\-()]{6,}\d")


class WhatsAppError(RuntimeError):
    pass


def normalize_phone(text: str, default_country: str = "966") -> str | None:
    """E.164 digits (no +) from free text, or None. Saudi local forms (05xxxxxxxx,
    5xxxxxxxx) get the default country; explicit international (+/00) is kept."""
    if not text:
        return None
    text = text.translate(_DIGITS)
    for m in _CANDIDATE.finditer(text):
        raw = m.group(0)
        digits = re.sub(r"\D", "", raw)
        if raw.strip().startswith("+"):
            cand = digits
        elif digits.startswith("00"):
            cand = digits[2:]
        elif digits.startswith("0") and len(digits) == 10:
            cand = default_country + digits[1:]
        elif len(digits) == 9 and digits.startswith("5"):
            cand = default_country + digits
        elif digits.startswith(default_country) and len(digits) == len(default_country) + 9:
            cand = digits
        else:
            continue
        if 8 <= len(cand) <= 15 and not cand.startswith("0"):
            return cand
    return None


def phone_hash(number: str) -> str:
    """Stable dedupe key; the raw number is never stored in plain text."""
    return hmac.new(derive_key(settings.encryption_key), number.encode(), hashlib.sha256).hexdigest()


def configured() -> bool:
    return bool(settings.whatsapp_phone_number_id and settings.whatsapp_access_token)


def send_code(number: str, code: str, http: httpx.Client | None = None) -> str:
    """Send the code to `number` (E.164 digits) via WhatsApp Cloud API. Returns the
    WhatsApp message id. Raises WhatsAppError with an owner-actionable message."""
    if not configured():
        raise WhatsAppError(
            "واتساب غير مضبوط: اضبط WHATSAPP_PHONE_NUMBER_ID وWHATSAPP_ACCESS_TOKEN "
            "(WhatsApp Business Platform) في .env عشان الكود يتبعت على الرقم")
    url = (f"https://graph.facebook.com/{settings.meta_graph_version}/"
           f"{settings.whatsapp_phone_number_id}/messages")
    if settings.whatsapp_code_template:
        payload = {"messaging_product": "whatsapp", "to": number, "type": "template",
                   "template": {"name": settings.whatsapp_code_template,
                                "language": {"code": settings.whatsapp_template_language or "ar"},
                                "components": [{"type": "body",
                                                "parameters": [{"type": "text", "text": code}]}]}}
    else:
        # Only deliverable inside the 24h window (the person wrote to the business
        # number first); Meta refuses otherwise and the error says so.
        payload = {"messaging_product": "whatsapp", "to": number, "type": "text",
                   "text": {"body": f"أهلًا بيك في معين! كود الخطة المجانية بتاعك:\n{code}\n"
                                    "30 دقيقة معالجة بالذكاء الاصطناعي كل شهر. حمّل من https://getmaeen.com/"}}
    client = http or httpx.Client(timeout=20)
    try:
        r = client.post(url, json=payload,
                        headers={"authorization": f"Bearer {settings.whatsapp_access_token}"})
    except httpx.HTTPError as exc:
        raise WhatsAppError(f"تعذّر الوصول إلى WhatsApp API: {exc}"[:300]) from exc
    finally:
        if http is None:
            client.close()
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400 or "error" in data:
        err = (data.get("error") or {}).get("message") or r.text[:150]
        raise WhatsAppError(f"WhatsApp API رفض الإرسال ({r.status_code}): {err}"[:400])
    msgs = data.get("messages") or [{}]
    return str(msgs[0].get("id") or "")
