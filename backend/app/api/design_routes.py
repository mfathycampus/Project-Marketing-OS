import secrets
import uuid

import httpx

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_session
from app.designs import factory
from app.designs.canva import oauth
from app.designs.canva import service as canva_service
from app.designs.canva.client import CanvaError
from app.designs.provider import DesignProvider
from app.designs.registry import REGISTRY, DesignSpecError
from app.designs.service import DesignService
from app.api.schemas import PreviewIn
from app.models import ContentItem
from app.storage.local import LocalStorage

router = APIRouter()
_pending_oauth: dict[str, str] = {}  # state -> verifier (single-process V1; move to DB/Redis with workers)


def get_designer(session: Session = Depends(get_session, scope="function")) -> DesignProvider:
    return factory.get_design_provider(session)


# a re-render can replace the file behind the same URL: make browsers re-check instead of using an old copy
NO_CACHE = {"Cache-Control": "no-cache"}


def _file(request: Request, path, media_type: str) -> Response:
    """Stream a stored file; "no-cache" + ETag means the browser asks every time but a revisit costs a 304."""
    st = path.stat()
    etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
    if etag in [x.strip() for x in request.headers.get("if-none-match", "").split(",")]:
        return Response(status_code=304, headers={**NO_CACHE, "ETag": etag})
    return FileResponse(path, media_type=media_type, headers={**NO_CACHE, "ETag": etag})


@router.post("/content-items/{item_id}/design")
def generate_design(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function"),
                    provider: DesignProvider = Depends(get_designer)):
    from app import voice_studio

    item = session.get(ContentItem, item_id)
    if item is not None and voice_studio.needs_voice(session, item):
        n = len(voice_studio.missing(item))
        raise HTTPException(409, f"الفيديو ده بصوتك: باقي {n} {'سطر' if n == 1 else 'سطور'} تسجّلها من صفحة «صوتي» "
                                 "وبعدها يتصمم لوحده")
    try:
        asset = DesignService(session, provider).generate(item_id, force=True)
    except LookupError:
        raise HTTPException(404, "content item not found")
    except DesignSpecError as exc:
        raise HTTPException(422, str(exc))
    except CanvaError as exc:
        raise HTTPException(502, str(exc))
    except ValueError as exc:  # waiting for a voice is a state conflict, not a server error
        raise HTTPException(409, str(exc))
    except Exception as exc:
        raise HTTPException(409 if "not allowed" in str(exc) else 500, str(exc))
    return {"asset_id": asset.id, "provider": asset.provider, "width": asset.width, "height": asset.height,
            "image_url": f"/api/v1/content-items/{item_id}/design/image", "external_url": asset.external_url}


@router.post("/content-items/{item_id}/rerender", status_code=202)
def rerender(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function"),
             provider: DesignProvider = Depends(get_designer)):
    """Make the post again after an edit (e.g. a new template), in the background. A post waiting for approval
    or approved-but-unpublished is withdrawn for the render and goes straight back to approval when it is
    ready, so an approved video can be remade with the project's current template/voice instead of being
    stuck with the old render. Open schedules are cancelled; a published post is never remade."""
    from sqlalchemy import select

    from app import voice_studio
    from app.content.service import move
    from app.content.state_machine import ContentStatus as S
    from app.models import Publication

    item = session.get(ContentItem, item_id)
    if item is None:
        raise HTTPException(404, "content item not found")
    if item.status not in ("draft", "ai_generated", "design_ready", "pending_approval", "approved"):
        raise HTTPException(409, "المنشور ده في مرحلة ما تسمحش بإعادة توليده")
    pubs = list(session.scalars(select(Publication).where(Publication.content_item_id == item.id)))
    if any(p.status in ("published", "publishing", "needs_check") for p in pubs):
        raise HTTPException(409, "المنشور ده اتنشر أو بيتنشر، ما ينفعش إعادة توليده")
    if voice_studio.needs_voice(session, item):
        n = len(voice_studio.missing(item))
        raise HTTPException(409, f"الفيديو ده بصوتك: باقي {n} {'سطر' if n == 1 else 'سطور'} تسجّلها من صفحة «صوتي» "
                                 "وبعدها يتصمم لوحده")
    resubmit = item.status in (S.PENDING_APPROVAL.value, S.APPROVED.value)
    waiting_voice = voice_studio.needs_claude_voice(session, item)
    try:  # withdrawn and queued in one transaction: a failed enqueue leaves it as it was
        if resubmit:
            for p in pubs:
                if p.status in ("scheduled", "awaiting_manual"):
                    p.status, p.last_error = "cancelled", "أُلغي لإعادة إنتاج المنشور ورجوعه للاعتماد"
            move(session, item, S.DRAFT, "withdrawn: made again after an edit")
            item.design = {**(item.design or {}), "resubmit": True}  # back to approval as soon as it is rendered
        if waiting_voice:
            # No render yet: it waits as a draft in the Muse voice-jobs queue; attaching the
            # voice re-renders it and the resubmit flag sends it back to approval.
            session.commit()
            return {"job_id": None, "status": item.status, "resubmit": resubmit, "waiting_voice": True}
        job = DesignService(session, provider).enqueue(item.id, force=True)
    except DesignSpecError as exc:
        session.rollback()
        raise HTTPException(422, str(exc))
    except ValueError as exc:  # waiting for a voice is a state conflict, not a server error
        session.rollback()
        raise HTTPException(409, str(exc))
    except Exception as exc:  # noqa: BLE001 - shown to the user
        session.rollback()
        raise HTTPException(409 if "not allowed" in str(exc) else 500, str(exc))
    return {"job_id": str(job.id), "status": item.status, "resubmit": resubmit, "waiting_voice": False}


@router.post("/content-items/{item_id}/video")
def render_video(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    try:
        v = DesignService(session, None).render_video(item_id)  # type: ignore[arg-type]
    except LookupError:
        raise HTTPException(404, "content item not found")
    except (ValueError, DesignSpecError) as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:  # noqa: BLE001 - shown to the user
        raise HTTPException(500, str(exc))
    return {"video_url": f"/api/v1/content-items/{item_id}/video", "duration_ms": v.duration_ms}


@router.get("/content-items/{item_id}/video")
def design_video(item_id: uuid.UUID, request: Request, session: Session = Depends(get_session, scope="function")):
    if session.get(ContentItem, item_id) is None:
        raise HTTPException(404, "content item not found")
    video = DesignService(session, None).latest_video(item_id)  # type: ignore[arg-type]
    if video is None:
        raise HTTPException(404, "no video yet")
    path, mime = LocalStorage()._path(video.storage_key), video.mime_type
    session.close()  # the database connection goes back to the pool before the (long) transfer starts
    # streamed from disk with Range support (players seek, Instagram downloads in parts), ETag for revalidation
    return _file(request, path, mime)


@router.get("/designs/health")
def designs_health():
    return factory.health()


@router.get("/content-items/{item_id}/design/image")
def design_image(item_id: uuid.UUID, request: Request, format: str | None = None, platform: str | None = None,
                 session: Session = Depends(get_session, scope="function")):
    """Pages show many of these at once (often on a phone): only the lookup touches the database, the session is
    closed before any image work, and plain files are streamed from disk with an ETag so a revisit gets a 304."""
    item = session.get(ContentItem, item_id)
    if item is None:
        raise HTTPException(404, "content item not found")
    storage = LocalStorage()
    selected = (item.design or {}).get("platform_assets", {}).get(platform or "")
    shaped = bool(selected) and storage._path(selected["storage_key"]).is_file()
    if shaped:
        path, mime = storage._path(selected["storage_key"]), "image/png"
    else:
        asset = DesignService(session, None).latest_asset(item_id)  # type: ignore[arg-type]
        if asset is None:
            raise HTTPException(404, "no design yet")
        path, mime = storage._path(asset.storage_key), asset.mime_type
    session.close()
    if format == "jpeg":
        data = path.read_bytes()
        if shaped and platform == "reel_cover":  # a 9:16 cover is used as it is, never re-shaped
            import io

            from PIL import Image
            buf = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").save(buf, "JPEG", quality=92)
            return Response(buf.getvalue(), media_type="image/jpeg", headers=NO_CACHE)
        from app.social.images import instagram_jpeg  # Instagram: JPEG in an accepted shape

        return Response(instagram_jpeg(data), media_type="image/jpeg", headers=NO_CACHE)
    return _file(request, path, mime)


@router.get("/canva/connect")
def canva_connect():
    verifier, challenge = oauth.generate_pkce()
    state = secrets.token_urlsafe(24)
    _pending_oauth[state] = verifier
    return RedirectResponse(oauth.authorize_url(state, challenge))


@router.get("/canva/callback")
def canva_callback(code: str, state: str, session: Session = Depends(get_session, scope="function")):
    verifier = _pending_oauth.pop(state, None)
    if verifier is None:
        raise HTTPException(400, "invalid or expired state")
    try:
        tokens = oauth.exchange_code(code, verifier)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"Canva token exchange failed: {exc.response.status_code} {exc.response.text[:300]}")
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Canva unreachable: {exc}")
    try:
        canva_service.save_tokens(session, tokens)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(500, f"Could not store Canva tokens, check ENCRYPTION_KEY in .env: {exc}")
    return canva_service.status(session)


@router.get("/canva/status")
def canva_status(session: Session = Depends(get_session, scope="function")):
    return canva_service.status(session)


@router.get("/canva/brand-templates")
def canva_brand_templates(session: Session = Depends(get_session, scope="function")):
    """Brand templates that have autofill data fields (id + title only)."""
    try:
        items = canva_service.get_client(session).list_brand_templates()
    except CanvaError as exc:
        raise HTTPException(502, str(exc))
    return [{"id": t.get("id"), "title": t.get("title")} for t in items]


@router.get("/canva/brand-templates/{template_id}/dataset")
def canva_template_dataset(template_id: str, template_key: str | None = None,
                           session: Session = Depends(get_session, scope="function")):
    """Data fields of a template plus a ready-to-paste CANVA_TEMPLATE_MAP entry."""
    try:
        dataset = canva_service.get_client(session).brand_template_dataset(template_id)
    except CanvaError as exc:
        raise HTTPException(502, str(exc))
    names = {k.lower(): k for k in dataset}
    spec = REGISTRY.get(template_key or "")
    fields = {f.name: names[f.name] for f in spec.fields if f.name in names} if spec else {}
    entry = {template_key: {"brand_template_id": template_id, "fields": fields}} if spec else None
    return {"fields": {k: v.get("type") for k, v in dataset.items()}, "template_map_entry": entry}


@router.post("/projects/{project_id}/campaigns/{campaign_id}/designs", status_code=202)
def queue_campaign_designs(project_id: uuid.UUID, campaign_id: uuid.UUID,
                           session: Session = Depends(get_session, scope="function"),
                           provider: DesignProvider = Depends(get_designer)):
    """Queue design jobs for every item that has no design yet. The worker renders them."""
    from app.models import Campaign

    c = session.get(Campaign, campaign_id)
    if c is None or c.project_id != project_id:
        raise HTTPException(404, "campaign not found")
    svc = DesignService(session, provider)
    queued, errors = 0, []
    for item in c.items:
        if item.status not in ("ai_generated", "draft"):
            continue
        try:
            svc.enqueue(item.id)
            queued += 1
        except DesignSpecError as exc:
            errors.append({"id": str(item.id), "error": str(exc)})
    return {"queued": queued, "errors": errors}


@router.post("/projects/{project_id}/campaigns/{campaign_id}/redesigns", status_code=202)
def queue_campaign_redesigns(project_id: uuid.UUID, campaign_id: uuid.UUID,
                             session: Session = Depends(get_session, scope="function"),
                             provider: DesignProvider = Depends(get_designer)):
    """Force a fresh responsive render for every safe-to-edit item in the campaign."""
    from app.models import Campaign

    c = session.get(Campaign, campaign_id)
    if c is None or c.project_id != project_id:
        raise HTTPException(404, "campaign not found")
    svc = DesignService(session, provider)
    queued, skipped, errors = 0, [], []
    safe = {"ai_generated", "draft", "design_ready"}
    for item in c.items:
        if item.status not in safe:
            skipped.append({"id": str(item.id), "status": item.status})
            continue
        try:
            svc.enqueue(item.id, force=True)
            queued += 1
        except Exception as exc:
            errors.append({"id": str(item.id), "error": str(exc)})
    return {"queued": queued, "skipped": skipped, "errors": errors}


@router.post("/content-items/{item_id}/preview")
def preview_design(item_id: uuid.UUID, body: PreviewIn, session: Session = Depends(get_session, scope="function"),
                   provider: DesignProvider = Depends(get_designer)):
    """The post as it would look with these (unsaved) edits, in one platform size: nothing is stored."""
    from dataclasses import replace

    from app.api.routes import apply_edit
    from app.designs.service import PLATFORM_SIZES

    item = session.get(ContentItem, item_id)
    if item is None:
        raise HTTPException(404, "content item not found")
    size = PLATFORM_SIZES.get(body.platform) or PLATFORM_SIZES["instagram_feed"]
    try:
        apply_edit(item, body.model_dump(exclude_unset=True, exclude={"platform"}))
        _, req, _ = DesignService(session, provider)._prepare(item.id, strict=True)
    except DesignSpecError as exc:
        raise HTTPException(422, f"القالب ده محتاج حقول ناقصة: {exc}")
    finally:
        session.rollback()  # a preview never changes the post
    render = getattr(provider, "render_platform", None) or provider.render
    result = render(replace(req, platform=body.platform, output_size=size))
    return Response(result.png, media_type="image/png", headers=NO_CACHE)
