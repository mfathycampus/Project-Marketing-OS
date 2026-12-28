"""Users, browser sessions, role permissions and the current user of a request.

Roles (global for now, one organisation):
- admin    (مدير):  everything, incl. users, connected accounts, deleting projects, the audit log
- reviewer (مراجع): edit + approve / reject / schedule / publish, autopilot settings
- editor   (كاتب):  create and edit content, generate designs, send for approval
"""
import contextvars
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

SESSION_COOKIE = "mos_session"
SESSION_DAYS = 14
LEVEL = {"view": 0, "edit": 1, "approve": 2, "admin": 3}
ROLE_LEVEL = {"editor": 1, "reviewer": 2, "admin": 3}
ROLE_AR = {"admin": "مدير", "reviewer": "مراجع", "editor": "كاتب"}


@dataclass
class Principal:
    id: str | None
    username: str
    role: str
    via: str  # session | basic | open | system
    csrf: str = ""


current: contextvars.ContextVar[Principal | None] = contextvars.ContextVar("current_principal", default=None)


def actor_name() -> str:
    p = current.get()
    return p.username if p else ""


# ---------------------------------------------------------------- passwords (stdlib scrypt, no extra package)

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2 ** 14, 8, 1
    dk = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        assert algo == "scrypt"
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(bytes.fromhex(dk)))
        return hmac.compare_digest(got.hex(), dk)
    except Exception:  # noqa: BLE001
        return False


def password_problem(password: str) -> str | None:
    if len(password) < 10:
        return "كلمة المرور قصيرة: 10 أحرف على الأقل"
    return None


# ---------------------------------------------------------------- sessions

def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(session: Session, user, ip: str = "", user_agent: str = "") -> tuple[str, str]:
    from app.models import UserSession

    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    session.add(UserSession(user_id=user.id, token_hash=token_hash(token), csrf=csrf, created_at=now,
                            last_seen_at=now, expires_at=now + timedelta(days=SESSION_DAYS),
                            ip=ip[:64], user_agent=user_agent[:300]))
    user.last_login_at = now
    session.commit()
    return token, csrf


def principal_from_token(session: Session, token: str) -> Principal | None:
    from app.models import User, UserSession

    row = session.execute(select(UserSession, User).join(User, User.id == UserSession.user_id)
                          .where(UserSession.token_hash == token_hash(token))).first()
    if row is None:
        return None
    s, u = row
    now = datetime.now(timezone.utc)
    if not u.active or _aware(s.expires_at) < now:
        return None
    if now - _aware(s.last_seen_at) > timedelta(minutes=5):  # sliding expiry, written at most every 5 min
        s.last_seen_at, s.expires_at = now, now + timedelta(days=SESSION_DAYS)
        session.commit()
    return Principal(id=str(u.id), username=u.username, role=u.role, via="session", csrf=s.csrf)


def end_session(session: Session, token: str) -> None:
    from app.models import UserSession

    row = session.scalar(select(UserSession).where(UserSession.token_hash == token_hash(token)))
    if row is not None:
        session.delete(row)
        session.commit()


_users_seen = False  # users are never deleted (only deactivated), so once seen this stays true


def users_exist(session: Session) -> bool:
    global _users_seen
    if _users_seen:
        return True
    from app.models import User

    found = bool(session.scalar(select(func.count()).select_from(User)))
    if found and not _TESTING:
        _users_seen = True
    return found


_TESTING = False  # tests create and drop databases; they turn the cache off


def bootstrap_admin(session: Session, username: str, password: str) -> bool:
    """First start after the upgrade: the existing APP_USER / APP_PASSWORD becomes the first admin."""
    from app.models import User

    if not password or users_exist(session):
        return False
    session.add(User(username=username or "admin", name="المدير", role="admin", password_hash=hash_password(password)))
    session.commit()
    return True


# ---------------------------------------------------------------- login throttling
# Kept in the database, not a process-local dict: a restart (or, later, more than one web
# process) must not reset the counter, and an attacker cycling through many ip|username keys
# must not be able to grow this without bound. Every write sweeps rows past the window first.

MAX_FAILURES, WINDOW_S = 5, 15 * 60


def login_blocked(session: Session, key: str) -> bool:
    from app.models import LoginFailure

    cutoff = _aware(datetime.now(timezone.utc)) - timedelta(seconds=WINDOW_S)
    count = session.scalar(select(func.count()).select_from(LoginFailure)
                           .where(LoginFailure.key == key, LoginFailure.at > cutoff))
    return (count or 0) >= MAX_FAILURES


def login_failed(session: Session, key: str) -> None:
    from app.models import LoginFailure

    cutoff = _aware(datetime.now(timezone.utc)) - timedelta(seconds=WINDOW_S)
    session.query(LoginFailure).filter(LoginFailure.at <= cutoff).delete(synchronize_session=False)
    session.add(LoginFailure(key=key))
    session.commit()


def login_attempt(session: Session, key: str) -> bool:
    """Reserve one attempt before the password is checked; False when the limit is reached.

    Counting first and recording the failure afterwards let parallel guesses all read the same count and pass
    together. Here every attempt is written (and committed) first and then counts itself: the k-th committed
    attempt sees at least k rows, so at most MAX_FAILURES attempts per window get through, however many arrive
    at once. A refused attempt removes its row (an attacker hammering a blocked key adds nothing); a correct
    password clears the key (login_ok); a wrong one leaves its row as the recorded failure."""
    from app.models import LoginFailure

    cutoff = _aware(datetime.now(timezone.utc)) - timedelta(seconds=WINDOW_S)
    session.query(LoginFailure).filter(LoginFailure.at <= cutoff).delete(synchronize_session=False)
    row = LoginFailure(key=key)
    session.add(row)
    session.commit()
    count = session.scalar(select(func.count()).select_from(LoginFailure)
                           .where(LoginFailure.key == key, LoginFailure.at > cutoff))
    if (count or 0) > MAX_FAILURES:
        session.delete(row)
        session.commit()
        return False
    return True


def login_ok(session: Session, key: str) -> None:
    from app.models import LoginFailure

    session.query(LoginFailure).filter(LoginFailure.key == key).delete(synchronize_session=False)
    session.commit()


# ---------------------------------------------------------------- permissions

_A = r"[0-9a-fA-F-]{36}"
RULES: list[tuple[str, re.Pattern, str]] = [  # (methods, path below /api/v1, level); first match wins
    ("*", re.compile(r"^/users(/.*)?$"), "admin"),
    ("*", re.compile(r"^/audit(/.*)?$"), "admin"),
    ("*", re.compile(r"^/system(/.*)?$"), "admin"),
    ("GET", re.compile(r"^/(meta|linkedin|canva|youtube|tiktok)/connect$"), "admin"),
    ("POST", re.compile(r"^/(meta|linkedin)/select$"), "admin"),
    ("DELETE", re.compile(rf"^/projects/{_A}/social-connections/{_A}$"), "admin"),
    ("DELETE", re.compile(rf"^/projects/{_A}$"), "admin"),
    ("POST", re.compile(rf"^/projects/{_A}/(archive|restore)$"), "admin"),
    ("GET", re.compile(rf"^/projects/{_A}/delete-summary$"), "admin"),
    ("POST", re.compile(r"^/media/bulk-delete$"), "admin"),
    ("POST", re.compile(rf"^/content-items/{_A}/(approve|reject|schedule)$"), "approve"),
    ("POST", re.compile(rf"^/projects/{_A}/campaigns/{_A}/(approve-all|schedule-all)$"), "approve"),
    ("POST", re.compile(rf"^/publications/{_A}/.+$"), "approve"),
    ("PUT", re.compile(rf"^/publications/{_A}/metrics$"), "edit"),
    ("PUT", re.compile(rf"^/projects/{_A}/autopilot$"), "approve"),
    ("POST", re.compile(rf"^/comments/{_A}/(reply|ignore|reopen)$"), "approve"),  # answers go out in the brand's name
    ("*", re.compile(rf"^/(projects/{_A}/comment-rules|comment-rules/{_A})$"), "approve"),
    ("POST", re.compile(rf"^/projects/{_A}/autopilot/run$"), "approve"),
    ("*", re.compile(rf"^/projects/{_A}/voice/(model|clone-settings|revoice)$"), "admin"),  # his voice: the owner only
]


def required_level(method: str, path: str) -> str:
    sub = path[len("/api/v1"):] if path.startswith("/api/v1") else path
    for methods, pattern, level in RULES:
        if (methods == "*" or methods == method) and pattern.match(sub):
            return level
    return "view" if method in ("GET", "HEAD", "OPTIONS") else "edit"


def allowed(role: str, level: str) -> bool:
    return ROLE_LEVEL.get(role, 0) >= LEVEL[level]
