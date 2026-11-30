"""Signed, short-lived links to a post's design and video, for the platforms that download them while publishing.

Before, those two URLs were open to anyone who had the post's id: an unpublished draft could be read by guessing
or leaking one UUID. Now an outsider needs `?exp=<unix time>&sig=<hmac>` made by this server (a signed-in user
still opens them with the session cookie as before). The key is ENCRYPTION_KEY when set, otherwise a random key
created once and kept in the storage folder, so links survive a restart.
"""
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlencode

LINK_SECONDS = 48 * 3600  # a reel can wait in Instagram's processing queue for hours before it is fetched
_KEY: bytes | None = None


def _key() -> bytes:
    global _KEY
    if _KEY is None:
        from app.config import settings

        if settings.encryption_key:
            _KEY = hashlib.sha256(b"media-links:" + settings.encryption_key.encode()).digest()
        else:
            from app.storage.local import LocalStorage

            store, name = LocalStorage(), "secrets/media-links.key"
            try:
                _KEY = store.get(name)
            except OSError:
                _KEY = secrets.token_bytes(32)
                store.put(name, _KEY)
    return _KEY


def _sig(item_id: str, kind: str, exp: int) -> str:
    return hmac.new(_key(), f"{str(item_id).lower()}:{kind}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def sign_query(item_id, kind: str, seconds: int = LINK_SECONDS, now: float | None = None) -> str:
    """`exp=..&sig=..` for item `item_id`'s "design" or "video"."""
    exp = int((now or time.time()) + seconds)
    return urlencode({"exp": exp, "sig": _sig(str(item_id), kind, exp)})


def signed_url(base: str, item_id, kind: str, query: dict | None = None) -> str:
    path = f"/api/v1/content-items/{item_id}/" + ("video" if kind == "video" else "design/image")
    extra = f"{urlencode(query)}&" if query else ""
    return f"{base.rstrip('/')}{path}?{extra}{sign_query(item_id, kind)}"


def valid(item_id: str, kind: str, exp: str | None, sig: str | None, now: float | None = None) -> bool:
    try:
        e = int(exp or "")
    except ValueError:
        return False
    if e < (now or time.time()) or not sig:
        return False
    return hmac.compare_digest(sig, _sig(item_id, kind, e))
