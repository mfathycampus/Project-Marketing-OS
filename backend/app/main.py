import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.design_routes import router as design_router
from app.api.linkedin_routes import router as linkedin_router
from app.api.connect_routes import router as connect_router
from app.api.meta_routes import router as meta_router
from app.api.publishing_routes import router as publishing_router
from app.api.routes import router
from app.api.studio_routes import router as studio_router
from app.api.media_routes import router as media_router
from app.api.manual_content_routes import router as manual_content_router
from app.api.insights_routes import router as insights_router
from app.api.autopilot_routes import router as autopilot_router
from app.api.auth_routes import router as auth_router
from app.api.voice_routes import router as voice_router
from app.api.dashboard_routes import router as dashboard_router
from app.api.claim_routes import router as claim_router
from app.api.comments_routes import router as comments_router
from app.api.integration_routes import router as integration_router
from app.api.balance_alert_routes import router as balance_alert_router
from app import heartbeat
from app.config import settings
from app.auth import auth_middleware
from app.ai.worker import CampaignWorker
from app.autopilot.worker import AutopilotWorker
from app.designs.worker import DesignWorker
from app.publishing.worker import InsightsWorker, PublishingWorker
from app.migrate import auto_migrate_if_sqlite


def _assign_existing_media() -> None:
    """Media saved before projects were separated gets its project where the data says whose it is."""
    from app.db import SessionLocal
    from app.media.library import assign_existing

    try:
        with SessionLocal() as session:
            result = assign_existing(session)
        if result["assigned"] or result["unassigned"]:
            logging.getLogger("uvicorn.error").info("media library: %s", result)
    except Exception:  # noqa: BLE001 - never block start-up; the media page shows unassigned items
        logging.getLogger("uvicorn.error").exception("assigning existing media to projects failed")


def _bootstrap_admin() -> None:
    """The existing APP_USER / APP_PASSWORD becomes the first admin user (once)."""
    from app.db import SessionLocal
    from app.security import bootstrap_admin

    try:
        with SessionLocal() as session:
            if bootstrap_admin(session, settings.app_user, settings.app_password):
                logging.getLogger("uvicorn.error").info("created the first admin user '%s'", settings.app_user)
    except Exception:  # noqa: BLE001
        logging.getLogger("uvicorn.error").exception("creating the first admin user failed")


@asynccontextmanager
async def lifespan(_: object):
    from app import observability

    observability.install()
    if settings.public_base_url and not settings.app_password:
        raise RuntimeError("APP_PASSWORD is required when PUBLIC_BASE_URL is configured")
    auto_migrate_if_sqlite()
    _bootstrap_admin()
    _assign_existing_media()
    logging.getLogger("uvicorn.error").info("Python: %s | design provider: %s", sys.executable, settings.design_provider)
    from app.worker import build_workers

    workers = build_workers() if settings.worker_enabled else []
    for w in workers:
        w.start()
    yield
    for w in workers:
        w.stop()


app = FastAPI(title="Project Marketing OS", lifespan=lifespan, docs_url=None)
app.middleware("http")(auth_middleware)
from app.observability import request_id_middleware  # noqa: E402 - added last = outermost: every request gets an id

app.middleware("http")(request_id_middleware)
from fastapi import Depends  # noqa: E402

from app.security.projects import guard as _project_guard  # noqa: E402

PROJECT_GUARD = [Depends(_project_guard)]  # who may see which project: checked before every API route
app.include_router(router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(design_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(publishing_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(meta_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(linkedin_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(connect_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(studio_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(media_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(manual_content_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(insights_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(autopilot_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(auth_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(voice_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(dashboard_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(comments_router, prefix="/api/v1", dependencies=PROJECT_GUARD)
app.include_router(integration_router, prefix="/api/v1")  # own API-key auth, no session/project guard
app.include_router(claim_router)  # public one-time code claim links (token is the secret)
app.include_router(balance_alert_router, prefix="/api/v1")  # own secret-header auth
from app.api.system_routes import router as system_router  # noqa: E402

app.include_router(system_router, prefix="/api/v1", dependencies=PROJECT_GUARD)


_ROOT = Path(__file__).resolve().parents[2]
_VERSION_FILE = _ROOT / "VERSION"


def _running_version() -> str:
    """The commit actually running. The auto-deploy fast-forwards the git checkout but does
    not rewrite VERSION (only the manual upload script does), so a stale VERSION file once
    reported an old commit while new code was live. Prefer the checkout's HEAD when present."""
    git = _ROOT / ".git"
    try:
        if git.is_file():  # a worktree: ".git" points at the real git dir
            git = Path(git.read_text(encoding="utf-8").strip().removeprefix("gitdir:").strip())
            if not git.is_absolute():
                git = _ROOT / git
        ref = (git / "HEAD").read_text(encoding="utf-8").strip()
        if ref.startswith("ref: "):
            name = ref[5:]
            ref_file = git / name
            if ref_file.is_file():
                sha = ref_file.read_text(encoding="utf-8").strip()
            else:  # packed refs have no loose file
                sha = next(
                    (line.split()[0] for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines()
                     if line.endswith(" " + name)),
                    "",
                )
        else:
            sha = ref
        if len(sha) >= 7:
            return sha[:7]
    except OSError:
        pass
    return _VERSION_FILE.read_text(encoding="utf-8").strip() if _VERSION_FILE.is_file() else "dev"


_VERSION = _running_version()


@app.get("/docs", include_in_schema=False)
def swagger_docs():
    """Swagger UI that sends the session CSRF token on writes.

    The token is fetched once from /api/v1/auth/me (same-origin cookie session)
    before Swagger initializes; requestInterceptor then adds X-CSRF-Token to
    every non-GET request, so admin actions like media bulk-delete work from
    /docs without a manual console step. No token is embedded in the page.
    """
    return HTMLResponse("""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Project Marketing OS - Swagger UI</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css"></head>
<body><div id="swagger-ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>
let csrfToken = "";
function initSwagger() {
  window.ui = SwaggerUIBundle({
    url: "/openapi.json",
    dom_id: "#swagger-ui",
    presets: [SwaggerUIBundle.presets.apis],
    layout: "BaseLayout",
    requestInterceptor: (req) => {
      const method = (req.method || "GET").toUpperCase();
      if (csrfToken && new URL(req.url, location.origin).origin === location.origin && !["GET", "HEAD", "OPTIONS"].includes(method)) {
        req.headers["X-CSRF-Token"] = csrfToken;
      }
      return req;
    }
  });
}
fetch("/api/v1/auth/me", {credentials: "same-origin"})
  .then((r) => r.json())
  .then((d) => { csrfToken = d.csrf || ""; })
  .catch(() => {})
  .finally(initSwagger);
</script></body></html>""")

@app.get("/health")
def health():
    """Liveness only (used by the public-URL check). Worker state is in /health/ready.
    `version` is the commit the server runs (the VERSION file the deploy adds), so an update can be confirmed."""
    return {"status": "ok", "version": _VERSION}


@app.get("/health/ready")
def ready():
    """503 when a background worker died or stopped beating, so a stalled scheduler is visible."""
    if settings.workers_external:  # the workers live in their own process: read their database heartbeats
        workers = heartbeat.snapshot_db()
        ok = all(w["ok"] for w in workers.values())
        body = {"status": "ok" if ok else "degraded", "workers": workers, "mode": "external"}
        return body if ok else JSONResponse(status_code=503, content=body)
    workers = heartbeat.snapshot()
    expected = settings.worker_enabled
    ok = all(w["ok"] for w in workers.values()) and (bool(workers) or not expected)
    body = {"status": "ok" if ok else "degraded", "workers": workers}
    return body if ok else JSONResponse(status_code=503, content=body)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/ui/")


_WEB = Path(__file__).resolve().parents[2] / "frontend"


class _RevalidatingStaticFiles(StaticFiles):
    """Frontend modules must revalidate on every load: without Cache-Control browsers
    heuristically cache JS for hours, so a deployed UI fix stays invisible (PR #90's
    funnel/medians card was live on the server but missing in the browser). ETag
    revalidation keeps unchanged files cheap (304)."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


if _WEB.exists():
    app.mount("/ui", _RevalidatingStaticFiles(directory=_WEB, html=True), name="ui")
