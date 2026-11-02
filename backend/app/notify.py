"""Push a short message to the person: Telegram (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID) and/or the
generic ALERT_WEBHOOK_URL (Slack/Teams-compatible). Never raises: a failed notice must not stop the work."""
import logging

import httpx

from app.config import settings

log = logging.getLogger("notify")


def enabled() -> bool:
    return bool((settings.telegram_bot_token and settings.telegram_chat_id) or settings.alert_webhook_url)


def send(text: str, link: str = "") -> bool:
    url = (settings.public_base_url.rstrip("/") + link) if (link and settings.public_base_url) else ""
    body = f"{text}\n{url}".strip()
    ok = False
    if settings.telegram_bot_token and settings.telegram_chat_id:
        try:
            r = httpx.post(f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                           json={"chat_id": settings.telegram_chat_id, "text": body,
                                 "disable_web_page_preview": True}, timeout=10)
            r.raise_for_status()
            ok = True
        except Exception:  # noqa: BLE001
            log.exception("telegram notice failed")
    if settings.alert_webhook_url:
        try:
            httpx.post(settings.alert_webhook_url, json={"text": body}, timeout=5).raise_for_status()
            ok = True
        except Exception:  # noqa: BLE001
            log.exception("webhook notice failed")
    return ok
