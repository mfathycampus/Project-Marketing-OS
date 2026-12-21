"""One-time claim links for platforms with no private reply (YouTube, TikTok, LinkedIn).

The activation code is never posted in a public comment. Instead the public reply carries a
random claim link bound to that one comment/person; only its SHA-256 hash is stored, it expires
(settings.claim_link_hours), and the code is shown exactly once, after an explicit POST (so link
scanners/prefetchers that GET the URL cannot burn it).
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import SocialComment


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def make_claim(session: Session, c: SocialComment, now: datetime) -> str:
    """Attach a fresh claim token to the comment and return the public claim URL."""
    token = secrets.token_urlsafe(32)
    c.claim_token_hash = _hash(token)
    c.claim_expires_at = now + timedelta(hours=settings.claim_link_hours)
    c.claimed_at = None
    session.commit()
    base = (settings.claim_base_url or settings.public_base_url or "https://marketing.getmaeen.com").rstrip("/")
    return f"{base}/claim/{token}"


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def peek(session: Session, token: str, now: datetime) -> SocialComment | None:
    """The comment behind a claim token, if the link is still usable. Does not consume it."""
    if not token or len(token) > 200:
        return None
    c = session.scalar(select(SocialComment).where(SocialComment.claim_token_hash == _hash(token)))
    if c is None or c.claimed_at is not None or not c.trial_code:
        return None
    if _aware(c.claim_expires_at) is None or _aware(c.claim_expires_at) < now:
        return None
    return c


def redeem(session: Session, token: str, now: datetime) -> str | None:
    """Consume the claim link and return the code once; None when invalid/expired/already used."""
    c = peek(session, token, now)
    if c is None:
        return None
    c.claimed_at = now
    session.commit()
    return c.trial_code
