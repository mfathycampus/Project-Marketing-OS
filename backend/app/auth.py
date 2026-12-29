"""Who is calling, may they do it, and the record of what they changed.

Modes
- open:   no users and no APP_PASSWORD (local quick start, tests) -> everything allowed, nothing asked.
- legacy: APP_PASSWORD set but no users yet (before the first start-up created the admin) -> HTTP Basic.
- users:  at least one user -> a browser session (login page, HttpOnly cookie, CSRF header on changes).
A few paths stay public: /health, the OAuth callbacks (protected by their signed state), the read-only
picture/video URLs Instagram downloads while publishing (only with a signature this server made, see
security/links.py; a signed-in user opens them as usual), the login itself and the static UI.
"""
import base64
import hmac
import logging
import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from app import db, security
from app.config import settings

log = logging.getLogger("auth")

_PUBLIC = (
    re.compile(r"^/health(/ready)?$"),
    re.compile(r"^/api/v1/(meta|linkedin|canva|youtube)/callback$"),
    re.compile(r"^/api/v1/tiktok/callback/$"),
    re.compile(r"^/api/v1/auth/(login|me)$"),
    re.compile(r"^/api/v1/integration/.*$"),  # API-key checked in integration_routes
    re.compile(r"^/claim/[A-Za-z0-9_-]+$"),  # one-time code claim link; the token itself is the secret
    re.compile(r"^/api/v1/webhooks/balance-alert$"),  # x-alert-secret checked in balance_alert_routes
    re.compile(r"^/ui(/.*)?$"),
    re.compile(r"^/$"),
)
_SIGNED_GET = re.compile(  # read-only media that the platforms fetch while publishing, with a signed link
    r"^/api/v1/content-items/([0-9a-fA-F-]{36})/(design/image|video)$")
_SAFE = ("GET", "HEAD", "OPTIONS")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                                "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
                                "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"),
}
# FastAPI's Swagger/ReDoc pages load their assets from jsDelivr; allow that CDN on those two
# documentation paths only, never on the app itself.
DOCS_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/ https://cdn.jsdelivr.net/npm/redoc@2/; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/ https://fonts.googleapis.com; "
            "img-src 'self' data: blob: https://fastapi.tiangolo.com; "
            "font-src 'self' data: https://fonts.gstatic.com; worker-src 'self' blob:; media-src 'self' blob:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def is_public(method: str, path: str, query=None) -> bool:
    if method == "OPTIONS":
        return True
    if method in ("GET", "HEAD") and (m := _SIGNED_GET.match(path)):
        from app.security import links

        q = query or {}
        return links.valid(m.group(1).lower(), "video" if m.group(2) == "video" else "design", q.get("exp"), q.get("sig"))
    return any(p.match(path) for p in _PUBLIC)


def credentials_ok(header: str | None) -> bool:
    """Legacy HTTP Basic with APP_USER / APP_PASSWORD (only before any user exists)."""
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        user, _, pwd = base64.b64decode(header[6:]).decode().partition(":")
    except Exception:  # noqa: BLE001
        return False
    return hmac.compare_digest(user.encode(), settings.app_user.encode()) and \
        hmac.compare_digest(pwd.encode(), settings.app_password.encode())


def client_ip(request) -> str:
    return request.client.host if request.client else ""


def _deny(status: int, msg: str) -> Response:
    return JSONResponse({"detail": msg}, status_code=status)


def _identify(request) -> tuple[security.Principal | None, Response | None]:
    with db.SessionLocal() as s:
        has_users = security.users_exist(s)
        if not has_users and not settings.app_password:
            return security.Principal(id=None, username="", role="admin", via="open"), None
        if not has_users:  # legacy single password: same lockout as the login form, keyed by IP
            header = request.headers.get("authorization")
            key = f"{client_ip(request)}|basic"
            if security.login_blocked(s, key):
                return None, _deny(429, "محاولات كثيرة. حاول بعد 15 دقيقة")
            if credentials_ok(header):
                security.login_ok(s, key)
                return security.Principal(id=None, username=settings.app_user, role="admin", via="basic"), None
            if header:  # a wrong password, not a browser's first unauthenticated request
                security.login_failed(s, key)
            return None, _deny(401, "سجّل الدخول أولًا")
        token = request.cookies.get(security.SESSION_COOKIE)
        p = security.principal_from_token(s, token) if token else None
        if p is None:
            return None, _deny(401, "سجّل الدخول أولًا")
        return p, None


def _audit(request, response_status: int, p: security.Principal | None) -> None:
    import uuid

    from app.models import AuditEvent

    route = request.scope.get("route")
    params = {k: str(v) for k, v in (request.scope.get("path_params") or {}).items()}
    action = f"{request.method} {getattr(route, 'path', request.url.path)}"
    if action.startswith(f"{request.method} /api/v1"):
        action = request.method + " " + action.split("/api/v1", 1)[1]
    try:
        with db.SessionLocal() as s:
            s.add(AuditEvent(user_id=uuid.UUID(p.id) if p and p.id else None, username=p.username if p else "",
                             action=action[:200], method=request.method, path=request.url.path[:500], params=params,
                             project_id=params.get("project_id"), status=response_status, ip=client_ip(request)))
            s.commit()
    except Exception:  # noqa: BLE001 - the audit must never break the request
        log.exception("audit write failed")


async def auth_middleware(request, call_next):
    path, method = request.url.path, request.method
    if is_public(method, path, request.query_params):
        response = await call_next(request)
    else:
        # database work (session lookup, audit row) runs in the thread pool: a SQLite write lock held by a worker
        # must never freeze the event loop and with it every other request
        p, denied = await run_in_threadpool(_identify, request)
        if denied is not None:
            response = denied
        else:
            level = security.required_level(method, path)
            if p.via == "session" and method not in _SAFE and \
                    not hmac.compare_digest(request.headers.get("x-csrf-token", ""), p.csrf):
                response = _deny(403, "انتهت صلاحية الصفحة؛ أعد تحميلها")
            elif not security.allowed(p.role, level):
                response = _deny(403, f"هذا الإجراء ليس من صلاحيات دور «{security.ROLE_AR.get(p.role, p.role)}»")
                if p.via != "open":
                    await run_in_threadpool(_audit, request, 403, p)  # refused attempts are worth knowing about too
            else:
                token = security.current.set(p)
                try:
                    response = await call_next(request)
                finally:
                    security.current.reset(token)
                if method not in _SAFE and path.startswith("/api/v1/") and p.via != "open":
                    await run_in_threadpool(_audit, request, response.status_code, p)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    if path in ("/docs", "/redoc"):
        response.headers["Content-Security-Policy"] = DOCS_CSP
    if request.headers.get("x-forwarded-proto") == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


# kept for imports elsewhere
basic_auth_middleware = auth_middleware
