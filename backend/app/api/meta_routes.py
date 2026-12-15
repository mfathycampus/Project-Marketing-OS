import json
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_session, utcnow
from app.designs.canva.crypto import decrypt
from app.models import MetaPending, Project, SocialConnection
from app.social import meta

router = APIRouter()


class SelectIn(BaseModel):
    pending_id: uuid.UUID
    page_id: str


def _ui(project_id, suffix: str) -> RedirectResponse:
    return RedirectResponse(f"/ui/#/p/{project_id}/publish?{suffix}")


def _configured() -> bool:
    return bool(settings.meta_app_id and settings.meta_app_secret)


@router.get("/meta/status")
def meta_status():
    return {"configured": _configured(), "redirect_uri": settings.meta_redirect_uri,
            "public_base_url_set": bool(settings.public_base_url),
            "instagram_ready": _configured()}  # without PUBLIC_BASE_URL images are hosted via the linked Page


@router.get("/meta/connect")
def meta_connect(project_id: uuid.UUID, comments: bool = False, session: Session = Depends(get_session, scope="function")):
    if not _configured():
        raise HTTPException(400, "META_APP_ID / META_APP_SECRET are not set in .env")
    if session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    return RedirectResponse(meta.login_url(project_id, comments=comments))


@router.get("/meta/callback")
def meta_callback(state: str, code: str | None = None, error: str | None = None,
                  error_description: str | None = None, session: Session = Depends(get_session, scope="function")):
    try:
        project_id = meta.read_state(state)
    except meta.MetaError as exc:
        raise HTTPException(400, str(exc))
    if error or not code:
        return _ui(project_id, "meta_error=" + quote(error_description or error or "cancelled"))
    client = meta.MetaClient()
    try:
        token = client.exchange_code(code)
        pages = client.pages(token)
    except (meta.MetaError, Exception) as exc:  # noqa: BLE001 - shown to the user, never contains tokens
        return _ui(project_id, "meta_error=" + quote(str(exc)[:300]))
    if not pages:  # /me/accounts can be empty for Business-owned Pages: look up the granted ones directly
        pages = [pg for pg in (client.page_by_id(i, token) for i in client.granted_page_ids(token))
                 if pg and pg.get("access_token")]
    if not pages:
        who = client.whoami(token)
        hint = (f"لم تُرجع Meta أي صفحة. الحساب: {who['name'] or 'غير معروف'}. "
                f"الصلاحيات الممنوحة: {', '.join(who['granted']) or 'لا شيء'}")
        if "pages_show_list" not in who["granted"]:
            hint += " | ناقصة pages_show_list"
        else:
            hint += (" | الصلاحيات ممنوحة لكن لم تُحدَّد صفحة في موافقة Facebook: افتح "
                     "facebook.com/settings?tab=business_tools ← تطبيقك ← View and edit ← حدّد الصفحة ثم احفظ، وأعد الربط")
        return _ui(project_id, "meta_error=" + quote(hint))
    if len(pages) == 1:
        meta.save_selection(session, project_id, pages[0])
        session.commit()
        return _ui(project_id, "connected=1")
    pending = MetaPending(project_id=project_id, payload_enc=meta.pending_payload(pages), created_at=utcnow())
    session.add(pending)
    session.commit()
    return _ui(project_id, f"pick={pending.id}")


@router.get("/meta/pending/{pending_id}")
def pending_pages(pending_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    pending = session.get(MetaPending, pending_id)
    if pending is None:
        raise HTTPException(404, "selection expired, connect again")
    pages = json.loads(decrypt(pending.payload_enc))
    return [{"id": p["id"], "name": p.get("name", ""),
             "instagram": (p.get("instagram_business_account") or {}).get("username")} for p in pages]


@router.post("/meta/select")
def select_page(body: SelectIn, session: Session = Depends(get_session, scope="function")):
    pending = session.get(MetaPending, body.pending_id)
    if pending is None:
        raise HTTPException(404, "selection expired, connect again")
    page = next((p for p in json.loads(decrypt(pending.payload_enc)) if p["id"] == body.page_id), None)
    if page is None:
        raise HTTPException(404, "page not in the list")
    conns = meta.save_selection(session, pending.project_id, page)
    session.delete(pending)
    session.commit()
    return [{"platform": c.platform, "account_name": c.account_name} for c in conns]


@router.get("/projects/{project_id}/social-connections")
def list_connections(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    rows = session.scalars(select(SocialConnection).where(SocialConnection.project_id == project_id))
    return [{"id": c.id, "platform": c.platform, "account_name": c.account_name, "status": c.status,
             "last_error": c.last_error, "expires_at": c.expires_at} for c in rows]


@router.delete("/projects/{project_id}/social-connections/{conn_id}", status_code=204)
def disconnect(project_id: uuid.UUID, conn_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    conn = session.get(SocialConnection, conn_id)
    if conn is None or conn.project_id != project_id:
        raise HTTPException(404, "connection not found")
    session.delete(conn)
    session.commit()


@router.get("/meta/check-public-url")
def check_public_url():
    """Can the internet reach this server? Instagram fetches images from PUBLIC_BASE_URL."""
    import httpx

    base = settings.public_base_url.rstrip("/")
    if not base:
        return {"ok": False, "detail": "PUBLIC_BASE_URL is not set"}
    try:
        r = httpx.get(f"{base}/health", timeout=15, follow_redirects=True)
        return {"ok": r.status_code == 200 and r.json().get("status") == "ok", "status": r.status_code,
                "detail": "reachable" if r.status_code == 200 else f"HTTP {r.status_code}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"not reachable: {exc}"}


@router.get("/projects/{project_id}/meta/diagnose")
def meta_diagnose(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Why are Facebook / Instagram results missing? Permissions each connection's token carries, and what Meta
    answers for the latest published post. Never returns tokens."""
    import httpx

    from app.models import ContentItem, Publication

    client = meta.MetaClient()
    out = {}
    for conn in session.scalars(select(SocialConnection).where(
            SocialConnection.project_id == project_id, SocialConnection.platform.in_(("facebook", "instagram")))):
        token = decrypt(conn.token_enc)
        info: dict = {"account": conn.account_name, "status": conn.status}
        try:
            scopes = client.token_scopes(token)
            info["scopes"] = scopes
            need = "read_insights" if conn.platform == "facebook" else "instagram_manage_insights"
            info["insights_permission"] = need in scopes
        except (meta.MetaError, httpx.HTTPError) as exc:
            info["scopes_error"] = str(exc)[:300]
        pub = session.scalar(select(Publication).where(
            Publication.project_id == project_id, Publication.platform == conn.platform,
            Publication.status == "published", Publication.external_id.is_not(None))
            .order_by(Publication.published_at.desc()).limit(1))
        if pub is not None:
            item = session.get(ContentItem, pub.content_item_id)
            try:
                if conn.platform == "instagram":
                    sample = client.ig_media_stats(pub.external_id, token)
                elif item is not None and item.media_type == "video":
                    sample = client.fb_video_stats(pub.external_id, token, conn.account_id)
                else:
                    sample = client.fb_post_stats(pub.external_id, token)
            except (meta.MetaError, httpx.HTTPError) as exc:
                sample = {"error": str(exc)[:300]}
            info["latest_post"] = {"published_at": pub.published_at.isoformat() if pub.published_at else None,
                                   "media_type": item.media_type if item else None, "result": sample}
        out[conn.platform] = info
    return out
