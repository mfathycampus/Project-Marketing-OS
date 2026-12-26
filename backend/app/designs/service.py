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
from app.designs.pro_templates import LOOKS
from app.voice_studio import take_paths, voiceover_path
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
RENDER_VERSION = 4


def video_look(brand_style: str, design_look: str) -> str:
    """The brand's chosen video look, or (auto) the light look that matches this post's design look."""
    from app.video.themes import FROM_DESIGN, THEMES

    if brand_style and brand_style != "auto" and brand_style in THEMES:
        return brand_style
    return FROM_DESIGN.get(design_look or "", "clean")


def fill_scene_media(scenes: list[str], chosen: list[str], library: list[dict], cta: str,
                     stats: list[str], compare: list[str], usage: dict | None = None) -> list[str]:
    """One screen recording (or screenshot) per scene: the AI's picks first, and every empty slot filled with the
    library item whose description best matches the scene's words, never the same item twice in one video.
    Stat / comparison scenes and the closing call-to-action keep their own visuals. `usage` (recent posts showing
    each item) breaks ties toward screens the feed has not shown lately, so videos do not all reuse one clip."""
    from app.designs.assets import _tokens, looks_like_logo

    pool = [m for m in library if m.get("status") != "hold"  # hold: never picked automatically
            and (m.get("kind") == "video" or (m.get("kind") == "image" and not looks_like_logo(m)))]
    held = {m["id"] for m in library if m.get("status") == "hold"}
    out = [(m if m not in held else "") for m in (chosen + [""] * len(scenes))[:len(scenes)]]  # a pick put on hold since is refilled
    if not pool:
        return out
    used = {m for m in out if m}
    videos_first = sorted(pool, key=lambda m: m.get("kind") != "video")
    for i, text in enumerate(scenes):
        is_cta = i == len(scenes) - 1 and cta and text.replace("*", "") == cta
        busy = (i < len(stats) and stats[i]) or (i < len(compare) and compare[i])
        if out[i] or is_cta or busy:
            continue
        words = _tokens(text.replace("*", ""))
        free = [m for m in videos_first if m["id"] not in used]
        if not free:
            break
        usage = usage or {}
        best = max(free, key=lambda m: (len(words & _tokens(f"{m.get('description', '')} {m.get('filename', '')}")),
                                        m.get("kind") == "video", -int(usage.get(m["id"], 0))))
        out[i] = best["id"]
        used.add(best["id"])
    return out


def choose_look(session: Session, item: ContentItem) -> str:
    """The look this project's feed has used least lately (ties: a stable pick per post), so neighbouring posts
    never wear the same clothes. A person can still set design["look"] by hand ("classic" = the old dark look)."""
    recent = session.scalars(select(ContentItem.design).where(
        ContentItem.project_id == item.project_id, ContentItem.id != item.id)
        # posts of one campaign are created in the same instant (Windows' clock ticks every ~15 ms): among them the
        # later date in the calendar is the nearer neighbour
        .order_by(ContentItem.created_at.desc(), ContentItem.planned_date.desc().nulls_last()).limit(12)).all()
    used = [(d or {}).get("look") for d in recent]
    last = next((u for u in used if u), None)
    seed = int(hashlib.sha256(str(item.id).encode()).hexdigest(), 16)
    return min((lk for lk in LOOKS if lk != last),
               key=lambda lk: (used.count(lk), (LOOKS.index(lk) + seed) % len(LOOKS)))


class DesignService:
    def __init__(self, session: Session, provider: DesignProvider, storage: LocalStorage | None = None):
        self.session = session
        self.provider = provider
        self.storage = storage or LocalStorage()
        self.last_qa: dict[str, dict | None] = {}  # renderer measurements of the last render, per size

    def _prepare(self, item_id: uuid.UUID, strict: bool = False):
        """`strict`: the person is choosing the layout right now (preview): a layout without its fields is an
        error to show them, not something to draw another way."""
        item = self.session.get(ContentItem, item_id)
        if item is None:
            raise LookupError("content item not found")
        if not isinstance(item.design, dict):  # very old rows: no design at all
            item.design = {}
        project = self.session.get(Project, item.project_id)
        brand = project.brand_profile
        fields = {**(item.design.get("fields", {}) or {})}
        from app.designs.registry import legacy_template

        template_key, why = legacy_template(item.design.get("template_key"), item.headline, item.cta, fields)
        if strict and why == "missing_fields":
            template_key, why = item.design.get("template_key"), ""
        if why:  # an older post: drawn with a layout that fits its data; the saved choice is left as it was
            log.info("post %s drawn as %s (%s)", item.id, template_key, why)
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
            return m.get("status") != "hold" and m.get("id") not in (logo_media_id, light_id) and \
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
            from app.content.variety import media_usage

            candidate = choose_best_image(
                [m for m in project_media if usable(m)],
                " ".join([item.headline, item.caption, str(fields.get("description", ""))]),
                template_key, usage=media_usage(self.session, item.project_id, exclude=item.id),
            )
            if candidate:
                image_media_id = candidate["id"]
                fields["image_media_id"] = image_media_id
                item.design = {**item.design, "fields": fields, "image_selection": "automatic"}
        values = build_values(template_key, item.headline, item.cta, fields)
        image_media_id = item.design.get("fields", {}).get("image_media_id")
        look = item.design.get("look")
        if look not in LOOKS and look != "classic":
            look = choose_look(self.session, item)
            item.design = {**item.design, "look": look}
        req = DesignRequest(
            template_key=template_key,
            values=values,
            primary_color=brand.primary_color if brand else "#0F766E",
            secondary_color=brand.secondary_color if brand else "#F59E0B",
            brand_name=brand.name if brand else project.name,
            logo=lib.resolve(logo_media_id, pid) or "",
            logo_light=light_path,
            logo_position=getattr(brand, "logo_position", "top_right") or "top_right",
            video_style=getattr(brand, "video_style", None) or "auto",
            # the post's own choice (edit dialog) wins over the project's setting
            video_template=item.design.get("video_template") or getattr(brand, "video_template", None) or "classic",
            video_voice=getattr(brand, "video_voice", None) or "auto",
            website=getattr(brand, "website", "") or "",
            offer=getattr(brand, "offer", "") or "",
            image_path=lib.resolve(image_media_id, pid) or "",
            image_focus=lib.focus_of(image_media_id, pid),
            look="" if look == "classic" else look,
        )
        if item.media_type == "video" and req.video_voice in ("mine", "clone"):
            from app.voice_studio import adopt_recorded

            # a sentence he already recorded for another post is spoken in his real voice here too, never
            # generated again (copied before the request is built, so the digest sees it)
            adopt_recorded(self.session, item, commit=False)  # same storage take_paths reads
        if item.media_type == "video":
            from app.content.variety import media_usage

            video = self._video_request(item, values, req, usage=media_usage(self.session, item.project_id, item.id))
        else:
            video = None
        video_signature = video.__dict__ if video else None
        if video_signature and video_signature.get("video_template") == "classic":
            # Preserve hashes for old/default renders; custom template choices must invalidate cached videos.
            video_signature = {k: v for k, v in video_signature.items() if k != "video_template"}
        if video_signature is not None and not video_signature.get("voiceover"):
            video_signature = {k: v for k, v in video_signature.items() if k != "voiceover"}  # old hashes stay valid
        digest = hashlib.sha256(
            json.dumps([RENDER_VERSION, getattr(self.provider, "name", "video"), template_key, values, req.primary_color, req.secondary_color, req.logo, req.logo_light,
                        req.image_path, req.image_focus, req.look,
                        video_signature], sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()[:24]
        req.idempotency_key = f"{item.id}:{digest}"
        return item, req, digest

    @staticmethod
    def _video_request(item: ContentItem, values: dict, req: DesignRequest, usage: dict | None = None) -> VideoRequest:
        scenes = scenes_for(values.get("headline", ""), values.get("description", ""), values.get("price", ""),
                            item.cta, item.design.get("video_scenes"))
        library = get_library().list(project_id=str(item.project_id))
        known = {m["id"] for m in library if m.get("status") != "hold"}  # hold picks are refilled, not rendered
        chosen = [m if m in known else "" for m in item.design.get("video_media") or []]  # deleted media: refill
        media_ids = fill_scene_media(scenes, chosen, library, item.cta, list(item.design.get("video_stats") or []),
                                     list(item.design.get("video_compare") or []), usage=usage)
        if media_ids != list(item.design.get("video_media") or []):
            # kept on the post: the next render shows the same screens, and later posts know these were shown
            item.design = {**item.design, "video_media": media_ids}
        uploaded = voiceover_path(item)  # his own audio for the whole video wins over every other voice
        return VideoRequest(scenes=scenes, cta=item.cta, brand_name=req.brand_name, primary_color=req.primary_color,
                            secondary_color=req.secondary_color, aspect=PLATFORM_ASPECT.get(item.platform, "9:16"),
                            music_seed=str(item.id), music_project=str(item.project_id),
                            voice="" if uploaded or req.video_voice in ("off", "mine", "clone", "muse") else voice.current_voice(),
                            takes=take_paths(item) if req.video_voice in ("mine", "clone") and not uploaded else [],
                            voiceover=uploaded,
                            broll=[q for q in item.design.get("video_broll") or [] if q.strip()] if broll.enabled() else [],
                            media=[get_library().resolve(m, str(item.project_id)) or "" for m in media_ids],
                            stats=list(item.design.get("video_stats") or []), logo=req.logo, logo_light=req.logo_light,
                            style=video_look(req.video_style, req.look), compare=list(item.design.get("video_compare") or []),
                            media_focus=[get_library().focus_of(m, str(item.project_id)) for m in media_ids],
                            end_url=req.website, end_offer=req.offer, video_template=req.video_template)

    @staticmethod
    def _rendered_voice(item: ContentItem, vreq: VideoRequest) -> dict:
        """What actually spoke in this render, stamped on the item so approval,
        scheduling and publishing can prove it instead of guessing from the
        global TTS engine label (which always names edge-tts/Hamed)."""
        if vreq.voiceover:
            return {"kind": "voiceover", "key": (item.design or {}).get("voiceover", {}).get("key", "")}
        if any(vreq.takes):
            return {"kind": "takes"}
        if vreq.voice:
            return {"kind": "tts", "voice": vreq.voice}
        return {"kind": "none"}

    def _reel_cover(self, item: ContentItem, digest: str, req: DesignRequest) -> dict | None:
        """The reel's cover: the hook as the headline over the post's design, its text inside the middle 3:4 that the
        profile grid shows (an auto-picked video frame is usually half a sentence on a blank background)."""
        render = getattr(self.provider, "render_platform", None)
        if render is None:
            return None
        hook = ((item.design.get("video_scenes") or [""])[0] or req.values.get("headline", "")).replace("*", "")
        try:
            result = render(replace(req, platform="reel_cover", output_size=(1080, 1920),
                                    values={**req.values, "headline": hook or req.values.get("headline", "")}))
        except Exception:  # noqa: BLE001 - no cover is better than no video
            log.exception("reel cover failed for %s", item.id)
            return None
        key = f"designs/{item.project_id}/{item.id}/{digest}-reel_cover.png"
        self.storage.put(key, result.png)
        return {"storage_key": key, "width": 1080, "height": 1920, "layout": "cover"}

    def enqueue(self, item_id: uuid.UUID, force: bool = False) -> DesignJob:
        """Create (or reuse) a design job and mark the item DESIGN_PENDING. Rendering happens in run_job."""
        item, req, _ = self._prepare(item_id)
        if item.media_type == "video" and req.video_voice == "muse":
            from app.voice_studio import needs_claude_voice

            if needs_claude_voice(self.session, item):
                raise ValueError("الفيديو بانتظار صوت Muse: هيتولّد ويركّب تلقائيًا من غير رفع يدوي")
        job = self.session.scalar(select(DesignJob).where(DesignJob.idempotency_key == req.idempotency_key))
        if job and job.status in ("pending", "processing"):
            return job
        if job and job.status == "completed" and not force:
            return job
        if job is None:
            job = DesignJob(content_item_id=item.id, provider=self.provider.name,
                            idempotency_key=req.idempotency_key, attempts=0)
        job.status, job.error = "pending", None
        if not (item.design or {}).get("preserve_status"):
            if item.status == S.DRAFT.value:  # e.g. a video post turned back into an image: draft has no direct path
                move(self.session, item, S.AI_GENERATED, "back in production for a new design")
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

            if item.media_type == "video" and req.video_voice == "clone" and not voiceover_path(item):
                from app import voice_studio

                with HEAVY:  # the lines he did not record, generated in his voice (CPU-heavy, like a render)
                    made = voice_studio.fill_clone_takes(self.session, item)
                if made:
                    item, req, digest = self._prepare(job.content_item_id)
            with HEAVY:  # never at the same time as a studio video render
                self.last_qa = {}
                result = self.provider.render(req)
                self.last_qa["base"] = getattr(result, "qa", None)
                key = f"designs/{item.project_id}/{item.id}/{digest}.png"
                self.storage.put(key, result.png)
                platform_assets = self._create_platform_assets(item, digest, result.png, req)
                video = None
                if item.media_type == "video":
                    cover = self._reel_cover(item, digest, req)
                    if cover:
                        platform_assets["reel_cover"] = cover
                    vreq = self._video_request(item, req.values, req)
                    video = VideoRenderer().render(vreq)
                    vkey = f"videos/{item.project_id}/{item.id}/{digest}.mp4"
                    self.storage.put(vkey, video.mp4)
                    self.last_qa["video"] = self._check_video(video.mp4, vreq, req)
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
            if video is not None:
                item.design = {**item.design, "rendered_voice": self._rendered_voice(item, vreq)}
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
            preserve = bool((item.design or {}).get("preserve_status"))
            if preserve:  # file swap only: approval/schedule/status stay exactly as they were
                item.design = {k: v for k, v in item.design.items()
                               if k not in ("preserve_status", "preserve_media_type")}
            else:
                move(self.session, item, S.DESIGN_READY, "design ready")
            resubmit = bool((item.design or {}).get("resubmit")) and not preserve
            if resubmit:  # withdrawn for a new render: straight back to approval
                item.design = {k: v for k, v in item.design.items() if k != "resubmit"}
            self.session.commit()
            if resubmit:
                try:
                    from app.content.service import submit_for_approval

                    submit_for_approval(self.session, item)
                    self.session.commit()
                except Exception:  # noqa: BLE001 - it stays "design ready"; the card still offers "send for approval"
                    self.session.rollback()
                    log.exception("resubmit after render failed for %s", item.id)
            return asset
        except Exception as exc:
            self.session.rollback()
            job = self.session.get(DesignJob, job_id)
            item = self.session.get(ContentItem, job.content_item_id)
            job.status, job.error = "failed", str(exc)[:1000]
            if (item.design or {}).get("preserve_status"):
                restore = (item.design or {}).get("preserve_media_type")
                if restore:  # a failed swap leaves the post exactly as it was (e.g. still an image)
                    item.media_type = restore
                item.design = {k: v for k, v in item.design.items()
                               if k not in ("preserve_status", "preserve_media_type")}
            elif item.status == S.DESIGN_PENDING.value:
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


    @staticmethod
    def _check_video(mp4: bytes, vreq, req: DesignRequest) -> dict | None:
        """The finished file, as the platforms will see it (length, size, shape, sound): issues for the card."""
        try:
            from app.video.checks import check

            own = req.video_voice in ("mine", "clone")
            n = len(vreq.scenes)
            closing = n - 1 if n and vreq.cta and vreq.scenes[-1].replace("*", "") == vreq.cta.replace("*", "") else None
            voiced = [bool(vreq.takes[i]) if i < len(vreq.takes) else False for i in range(n)]
            return check(mp4, expect_voice=own, voiced=voiced, closing=closing, aspect=vreq.aspect)
        except Exception:  # noqa: BLE001 - a check that cannot run must not pass the video as fine
            log.exception("video check failed")
            return {"issues": [{"code": "video_unreadable", "severity": "error"}]}

    def render_video(self, item_id: uuid.UUID) -> VideoAsset:
        """(Re)build only the video of a video item, keeping its status (for approved/scheduled posts)."""
        item, req, digest = self._prepare(item_id)
        if item.media_type != "video":
            raise ValueError("هذا المنشور ليس فيديو")
        from app import voice_studio

        blocker = voice_studio.claude_voice_blocker(self.session, item)
        # a stale stamp is exactly what this rebuild fixes; only a missing voice-over blocks it
        if blocker and not voiceover_path(item):
            raise ValueError(blocker)
        asset = self.latest_asset(item.id)
        if asset is None:
            raise ValueError("ولّد التصميم أولًا")
        vreq = self._video_request(item, req.values, req)
        video = VideoRenderer().render(vreq)
        vkey = f"videos/{item.project_id}/{item.id}/{digest}.mp4"
        self.storage.put(vkey, video.mp4)
        vqa = self._check_video(video.mp4, vreq, req)
        from app.content.quality import summarize, visual_issues  # the new file replaces the old one's issues

        qa = (item.design or {}).get("qa") or {}
        kept = [i for i in qa.get("issues", []) if "video" not in (i.get("platforms") or [])]
        item.design = {**(item.design or {}), "qa": {**qa, **summarize(kept + visual_issues({"video": vqa}))},
                       "rendered_voice": self._rendered_voice(item, vreq)}
        v = VideoAsset(content_item_id=item.id, job_id=asset.job_id, storage_key=vkey,
                       width=video.width, height=video.height, duration_ms=video.duration_ms)
        self.session.add(v)
        self.session.commit()
        return v

    def latest_video(self, item_id: uuid.UUID) -> VideoAsset | None:
        return self.session.scalar(
            select(VideoAsset).where(VideoAsset.content_item_id == item_id).order_by(VideoAsset.created_at.desc()))


__all__ = ["DesignService", "DesignSpecError", "REGISTRY"]
