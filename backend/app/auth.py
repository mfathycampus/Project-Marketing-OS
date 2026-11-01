"""Optional HTTP Basic protection for the whole app (enable by setting APP_PASSWORD in .env).

Needed when the server is exposed through a public tunnel. A few paths must stay open:
- /health (the public-URL self check)
- /api/v1/meta/callback (Meta redirects the browser here; the signed state protects it)
- GET /api/v1/content-items/<uuid>/design/image (Instagram fetches the picture from the internet)
"""
import base64
import hmac
import re

from starlette.responses import Response

from app.config import settings

_PUBLIC = (
    re.compile(r"^/health$"),
    re.compile(r"^/api/v1/meta/callback$"),
    re.compile(r"^/api/v1/content-items/[0-9a-fA-F-]{36}/design/image$"),
)


def is_public(method: str, path: str) -> bool:
    if method == "OPTIONS":
        return True
    return any(p.match(path) for p in _PUBLIC)


def credentials_ok(header: str | None) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        user, _, pwd = base64.b64decode(header[6:]).decode().partition(":")
    except Exception:  # noqa: BLE001
        return False
    return hmac.compare_digest(user.encode(), settings.app_user.encode()) and \
        hmac.compare_digest(pwd.encode(), settings.app_password.encode())


async def basic_auth_middleware(request, call_next):
    if not settings.app_password or is_public(request.method, request.url.path):
        return await call_next(request)
    if credentials_ok(request.headers.get("authorization")):
        return await call_next(request)
    return Response("Authentication required", status_code=401,
                    headers={"WWW-Authenticate": 'Basic realm="Marketing OS", charset="UTF-8"'})
