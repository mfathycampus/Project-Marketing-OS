"""Push a short message to the person: Telegram (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID) and/or the
generic ALERT_WEBHOOK_URL (Slack/Teams-compatible). Never raises: a failed notice must not stop the work.

The Telegram keys can be set from the System page: they are written to .env, and every process (the website
and the workers) picks them up on the next notice, without a restart."""
import logging

import httpx

from app.config import _ROOT, settings

log = logging.getLogger("notify")
API = "https://api.telegram.org/bot{token}/{method}"
_ENV = (_ROOT / ".env", _ROOT / "backend" / ".env")
_cache: dict = {"stamp": None, "vals": {}}


def _from_env_files() -> dict:
    """TELEGRAM_* from the .env files, re-read only when one of them changed."""
    stamp = tuple(p.stat().st_mtime if p.exists() else 0 for p in _ENV)
    if stamp != _cache["stamp"]:
        vals = {}
        for p in _ENV:
            try:
                for line in p.read_bytes().decode("utf-8-sig", "replace").splitlines():
                    k, sep, v = line.partition("=")
                    if sep and not k.lstrip().startswith("#") and k.strip() in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
                        vals[k.strip()] = v.strip().strip("\"'")
            except OSError:
                continue
        _cache.update(stamp=stamp, vals=vals)
    return _cache["vals"]


def telegram() -> tuple[str, str]:
    """(token, chat id): the .env file wins over the values loaded at start (it may have been set since)."""
    try:
        vals = _from_env_files()
    except OSError:
        vals = {}
    return (vals.get("TELEGRAM_BOT_TOKEN") or settings.telegram_bot_token,
            vals.get("TELEGRAM_CHAT_ID") or settings.telegram_chat_id)


def enabled() -> bool:
    token, chat = telegram()
    return bool((token and chat) or settings.alert_webhook_url)


def tg_call(token: str, method: str, payload: dict | None = None, timeout: float = 10) -> dict:
    """One Telegram Bot API call; raises RuntimeError with Telegram's own explanation."""
    try:
        r = httpx.post(API.format(token=token, method=method), json=payload or {}, timeout=timeout)
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(f"Telegram unreachable: {exc}") from exc
    if not data.get("ok"):
        raise RuntimeError(data.get("description") or f"HTTP {r.status_code}")
    return data.get("result")


def send_telegram(token: str, chat: str, body: str) -> None:
    tg_call(token, "sendMessage", {"chat_id": chat, "text": body, "disable_web_page_preview": True})


def send(text: str, link: str = "") -> bool:
    url = (settings.public_base_url.rstrip("/") + link) if (link and settings.public_base_url) else ""
    body = f"{text}\n{url}".strip()
    ok = False
    token, chat = telegram()
    if token and chat:
        try:
            send_telegram(token, chat, body)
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
