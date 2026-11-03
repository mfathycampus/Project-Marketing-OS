import logging
import hashlib
import io
import json
import time
import uuid
from dataclasses import replace

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.content.service import move
from app.content.state_machine import ContentStatus as S
from app.designs.provider import DesignProvider, DesignRequest
from app.designs.assets import choose_best_image, find_light_logo, looks_like_logo
from app.designs.registry import REGISTRY, DesignSpecError, build_values
from app.models import ContentItem, DesignAsset, DesignJob, Project, VideoAsset
from app.storage.local import LocalStorage
from app.config import settings
from app.media.library import get_library
from app.video import broll, voice
from app.video.renderer import PLATFORM_ASPECT, VideoRenderer, VideoRequest, scenes_for

log = logging.getLogger(__name__)


PLATFORM_SIZES = {
    "instagram": (1080, 1080), "instagram_feed": (1080, 1350), "instagram_story": (1080, 1920),
    "facebook": (1200, 1200), "tiktok": (1080, 1920), "linkedin": (1200, 1200), "x": (1600, 900),
}


def _platform_png(data: bytes, size: tuple[int, int]) -> bytes | None:
    """Create a platform-sized PNG; leave invalid external-provider bytes untouched."""
    try:
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.fit(source.convert("RGB"), size, method=Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, "PNG", optimize=True)
            return out.getvalue()
    except (OSError, ValueError):
        return None


# bump when the renderers change, so posts get re-rendered instead of reusing an older design
RENDER_VERSION = 3


class DesignService:
    def __init__(self, session: Session, provider: DesignProvider, storage: LocalStorage | None = None):
        self.session = session
        self.provider = provider
        self.storage = storage or LocalStorage()
        self.last_qa: dict[str, dict | None] = {}  # renderer measurements of the last render, per size

    def _prepare(self, item_id: uuid.UUID):
        item = self.session.get(ContentItem, item_id)
        if item is None:
            raise LookupError("content item not found")
        project = self.session.get(Project, item.project_id)
        brand = project.brand_profile
        template_key = item.design.get("template_key", "")
        fields = {**(item.design.get("fields", {}) or {})}
        lib, pid = get_library(), str(item.project_id)  # only this project's media, never another brand's
        image_media_id = fields.get("image_media_id")
        if image_media_id and not lib.belongs(image_media_id, pid):
            fields.pop("image_media_id", None)
            image_media_id = None
            item.design = {**item.design, "fields": fields}
        logo_media_id = getattr(brand, "logo_media_id", None) if brand else None
        logo_path = lib.resolve(logo_media_id) or "" if logo_media_id else ""
        project_media = lib.list(project_id=pid)
        light_id = getattr(brand, "logo_light_media_id", None) if brand else None
        if not (light_id and lib.belongs(light_id, pid)):
            light_id = find_light_logo(project_media, logo_path, lib.resolve) if logo_path else None
        light_path = lib.resolve(light_id) or "" if light_id else ""

        def usable(m: dict) -> bool:  # never a logo, a copy of it, or an icon as the post's picture
            return m.get("id") not in (logo_media_id, light_id) and \
                not looks_like_logo(m, logo_path, lib.resolve(m.get("id")) or "")

        if image_media_id:
            try:
                picked = lib.get(image_media_id)
            except LookupError:
                picked = None
            if picked is None or not usable(picked):
                fields.pop("image_media_id", None)
                image_media_id = None
                item.design = {**item.design, "fields": fields, "image_selection": "automatic_excluded_logo"}
        if not image_media_id:
            candidate = choose_best_image(
                [m for m in project_media if usable(m)],
                " ".join([item.headline, item.caption, str(fields.get("description", ""))]),
                template_key,
            )
            if candidate:
                image_media_id = candidate["id"]
                fields["image_media_id"] = image_media_id
                item.design = {**item.design, "fields": fields, "image_selection": "automatic"}
        values = build_values(template_key, item.headline, item.cta, fields)
        image_media_id = item.design.get("fields", {}).get("image_media_id")
        req = DesignRequest(
            template_key=template_key,
            values=values,
            primary_color=brand.primary_color if brand else "#0F766E",
            secondary_color=brand.secondary_color if brand else "#F59E0B",
            brand_name=brand.name if brand else project.name,
            logo=lib.resolve(logo_media_id, pid) or "",
            logo_light=light_path,
            logo_position=getattr(brand, "logo_position", "top_right") or "top_right",
            video_style=getattr(brand, "video_style", None) or "modern",
            website=getattr(brand, "website", "") or "",
            offer=getattr(brand, "offer", "") or "",
            image_path=lib.resolve(image_media_id, pid) or "",
            image_focus=lib.focus_of(image_media_id, pid),
        )
        video = self._video_request(item, values, req) if item.media_type == "video" else None
        digest = hashlib.sha256(
            json.dumps([RENDER_VERSION, getattr(self.provider, "name", "video"), template_key, values, req.primary_color, req.secondary_color, req.logo, req.logo_light,
                        req.image_path, req.image_focus,
                        video.__dict__ if video else None], sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()[:24]
        req.idempotency_key = f"{item.id}:{digest}"
        return item, req, digest

    @staticmethod
    def _video_request(item: ContentItem, values: dict, req: DesignRequest) -> VideoRequest:
        scenes = scenes_for(values.get("headline", ""), values.get("description", ""), values.get("price", ""),
                            item.cta, item.design.get("video_scenes"))
        return VideoRequest(scenes=scenes, cta=item.cta, brand_name=req.brand_name, primary_color=req.primary_color,
                            secondary_color=req.secondary_color, aspect=PLATFORM_ASPECT.get(item.platform, "9:16"),
                            music_seed=str(item.id), music_project=str(item.project_id), voice=voice.current_voice(),
                            broll=[q for q in item.design.get("video_broll") or [] if q.strip()] if broll.enabled() else [],
                            media=[get_library().resolve(m, str(item.project_id)) or "" for m in item.design.get("video_media") or []],
                            stats=list(item.design.get("video_stats") or []), logo=req.logo, logo_light=req.logo_light,
                            style=req.video_style, compare=list(item.design.get("video_compare") or []),
                            media_focus=[get_library().focus_of(m, str(item.project_id)) for m in item.design.get("video_media") or []],
                            end_url=req.website, end_offer=req.offer)

    def enqueue(self, item_id: uuid.UUID, force: bool = False) -> DesignJob:
        """Create (or reuse) a design job and mark the item DESIGN_PENDING. Rendering happens in run_job."""
        item, req, _ = self._prepare(item_id)
        job = self.session.scalar(select(DesignJob).where(DesignJob.idempotency_key == req.idempotency_key))
        if job and job.status in ("pending", "processing"):
            return job
        if job and job.status == "completed" and not force:
            return job
        if job is None:
            job = DesignJob(content_item_id=item.id, provider=self.provider.name,
                            idempotency_key=req.idempotency_key, attempts=0)
        job.status, job.error = "pending", None
        if item.status != S.DESIGN_PENDING.value:
            move(self.session, item, S.DESIGN_PENDING, "design queued")
        self.session.add(job)
        self.session.commit()
        return job

    def run_job(self, job_id: uuid.UUID) -> DesignAsset | None:
        job = self.session.get(DesignJob, job_id)
        item, req, digest = self._prepare(job.content_item_id)
        job.status = "processing"  # idempotent: the worker may already have claimed it
        job.attempts += 1
        self.session.commit()
        try:
            # Render everything first, with no pending database writes: rendering takes seconds to minutes and a
            # pending write holds SQLite's lock the whole time ("database is locked" for every other writer).
            from app.heavy import HEAVY

            with HEAVY:  # never at the same time as a studio video render
                self.last_qa = {}
                result = self.provider.render(req)
                self.last_qa["base"] = getattr(result, "qa", None)
                key = f"designs/{item.project_id}/{item.id}/{digest}.png"
                self.storage.put(key, result.png)
                platform_assets = self._create_platform_assets(item, digest, result.png, req)
                video = None
                if item.media_type == "video":
                    video = VideoRenderer().render(self._video_request(item, req.values, req))
                    vkey = f"videos/{item.project_id}/{item.id}/{digest}.mp4"
                    self.storage.put(vkey, video.mp4)
            # then write it all in one short transaction
            job.external_job_id = result.external_job_id
            asset = DesignAsset(
                content_item_id=item.id, job_id=job.id, provider=self.provider.name,
                template_key=req.template_key, storage_key=key, width=result.width,
                height=result.height, external_url=result.external_url,
            )
            self.session.add(asset)
            # rendered_at changes the image URLs in the UI, so the browser shows the new render, not its cache
            item.design = {**(item.design or {}), "rendered_at": int(time.time())}
            if platform_assets:
                item.design = {**item.design, "platform_assets": platform_assets}
            # measured layout checks (Chromium) + copy checks, shown on the card; never fails a finished render
            try:
                from app.content.quality import check_item
                item.design = {**item.design, "qa": check_item(self.session, item, self.last_qa)}
            except Exception:  # noqa: BLE001
                log.exception("quality check failed for %s", item.id)
            if video is not None:
                self.session.add(VideoAsset(content_item_id=item.id, job_id=job.id, storage_key=vkey,
                                            width=video.width, height=video.height, duration_ms=video.duration_ms))
            job.status = "completed"
            move(self.session, item, S.DESIGN_READY, "design ready")
            self.session.commit()
            return asset
        except Exception as exc:
            self.session.rollback()
            job = self.session.get(DesignJob, job_id)
            item = self.session.get(ContentItem, job.content_item_id)
            job.status, job.error = "failed", str(exc)[:1000]
            if item.status == S.DESIGN_PENDING.value:
                move(self.session, item, S.AI_GENERATED, "design failed")
            self.session.commit()
            raise

    def _create_platform_assets(self, item: ContentItem, digest: str, base_png: bytes, req: DesignRequest | None = None) -> dict:
        """Render and persist concrete platform layouts, not crops of the base image. Pure rendering + files:
        it never touches the database (callers write the result in one short transaction)."""
        base = req or self._prepare(item.id)[1]
        assets: dict[str, dict] = {}
        for platform, size in PLATFORM_SIZES.items():
            platform_req = replace(base, platform=platform, output_size=size)
            renderer = getattr(self.provider, "render_platform", None)
            result = renderer(platform_req) if renderer else None
            data = result.png if result else _platform_png(base_png, size)
            if data is None:
                continue
            key = f"designs/{item.project_id}/{item.id}/{digest}-{platform}.png"
            self.storage.put(key, data)
            assets[platform] = {"storage_key": key, "width": size[0], "height": size[1], "layout": "responsive" if result else "crop_fallback"}
            self.last_qa[platform] = getattr(result, "qa", None) if result else None
        return assets

    def generate(self, item_id: uuid.UUID, force: bool = False) -> DesignAsset:
        """Synchronous convenience: enqueue then render now. `force` re-renders even when nothing changed
        (the user pressed "إعادة التصميم": they expect a fresh render, e.g. after an update)."""
        job = self.enqueue(item_id, force=force)
        if job.status == "completed":
            asset = self.session.scalar(select(DesignAsset).where(DesignAsset.job_id == job.id))
            item = self.session.get(ContentItem, item_id)
            if asset and item and not (item.design or {}).get("platform_assets"):
                versions = self._create_platform_assets(item, asset.storage_key.rsplit("/", 1)[-1].replace(".png", ""), self.storage.get(asset.storage_key))
                if versions:
                    item.design = {**(item.design or {}), "platform_assets": versions}
                    self.session.commit()
            return asset
        return self.run_job(job.id)

    def latest_asset(self, item_id: uuid.UUID) -> DesignAsset | None:
        return self.session.scalar(
            select(DesignAsset).where(DesignAsset.content_item_id == item_id)
            .order_by(DesignAsset.created_at.desc())
        )


    def render_video(self, item_id: uuid.UUID) -> VideoAsset:
        """(Re)build only the video of a video item, keeping its status (for approved/scheduled posts)."""
        item, req, digest = self._prepare(item_id)
        if item.media_type != "video":
            raise ValueError("هذا المنشور ليس فيديو")
        asset = self.latest_asset(item.id)
        if asset is None:
            raise ValueError("ولّد التصميم أولًا")
        video = VideoRenderer().render(self._video_request(item, req.values, req))
        vkey = f"videos/{item.project_id}/{item.id}/{digest}.mp4"
        self.storage.put(vkey, video.mp4)
        v = VideoAsset(content_item_id=item.id, job_id=asset.job_id, storage_key=vkey,
                       width=video.width, height=video.height, duration_ms=video.duration_ms)
        self.session.add(v)
        self.session.commit()
        return v

    def latest_video(self, item_id: uuid.UUID) -> VideoAsset | None:
        return self.session.scalar(
            select(VideoAsset).where(VideoAsset.content_item_id == item_id).order_by(VideoAsset.created_at.desc()))


__all__ = ["DesignService", "DesignSpecError", "REGISTRY"]
