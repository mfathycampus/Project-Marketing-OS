"""Media library: screenshots and screen recordings of your own product, used inside videos (phone mockup).

File based like the studio (no tables): media/<id>/ holds meta.json, the original file and a poster image.
The description is what Claude reads to decide which scene shows which media, so it should say what is on screen.

Every item belongs to one project (`project_id` in meta.json). Campaigns, designs and videos of a project only
ever see that project's media, so one brand's screenshots or logo never end up in another brand's posts.
Items with no project yet ("unassigned", e.g. uploaded before projects were separated) are never offered to
Claude or picked automatically until the user assigns them in the media page.

Every item also carries `feature` (which product feature the material shows, "" = none yet) and
`status` ("active" | "hold"). A "hold" item stays in the library and in the media page, but is never
offered to Claude and never picked automatically (scene fill, best image, music, light logo) until it is
activated again — that is how old materials are retired without deleting them. Items saved before these
fields existed have neither key: they read back as feature="" and status="active", so nothing already in
the library changes behaviour.
"""
import io
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from PIL import Image

from app.storage.local import LocalStorage

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".ogg"}
MAX_BYTES = 300 * 1024 * 1024
MAX_PARALLEL = 3  # uploads copied to disk at once; more wait for the user to try again (bounded temp space)
MIN_FREE = 2 * MAX_BYTES  # never fill the disk the database and the renders live on
_slots = threading.BoundedSemaphore(MAX_PARALLEL)
CHUNK = 1024 * 1024  # uploads are copied 1 MiB at a time, never held whole in memory


class MediaError(ValueError):
    pass


STATUSES = {"active", "hold"}
FEATURE_MAX = 80


def is_active(meta: dict) -> bool:
    """May this item be offered to Claude / picked automatically? Only an explicit "hold" says no;
    a missing status (saved before the field existed) means active."""
    return meta.get("status") != "hold"


def clean_feature(feature) -> str:
    return str(feature or "").strip()[:FEATURE_MAX]


def clean_status(status) -> str:
    status = str(status or "active").strip().lower()
    if status not in STATUSES:
        raise MediaError("حالة الوسائط يجب أن تكون active أو hold")
    return status


def _normalized(meta: dict) -> dict:
    """meta.json as every reader sees it: legacy items gain feature=""/status="active" on read
    (the file itself is only rewritten when the item is next updated)."""
    meta["feature"] = clean_feature(meta.get("feature"))
    meta["status"] = "hold" if meta.get("status") == "hold" else "active"
    return meta


_KEEP = object()  # "leave the project as it is" in update()


class MediaLibrary:
    def __init__(self, storage: LocalStorage | None = None):
        self.storage = storage or LocalStorage()

    def _dir(self, mid: str) -> Path:
        if not mid.isalnum():
            raise LookupError("media not found")
        return self.storage._path(f"media/{mid}")

    def _save(self, meta: dict) -> None:
        d = self._dir(meta["id"])
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---------- read ----------
    def get(self, mid: str) -> dict:
        try:
            return _normalized(json.loads((self._dir(mid) / "meta.json").read_text(encoding="utf-8")))
        except OSError as exc:
            raise LookupError("media not found") from exc

    def list(self, project_id: str | None = None, unassigned: bool = False,
             feature: str | None = None, status: str | None = None) -> list[dict]:
        """All items, one project's items (`project_id`), or the items not assigned to any project;
        optionally only one `feature` ("" = items with no feature yet) and/or one `status`."""
        if status is not None:
            status = clean_status(status)
        root = self.storage._path("media")
        out = []
        for d in root.iterdir() if root.is_dir() else []:
            try:
                m = self.get(d.name)
            except (LookupError, ValueError):
                continue
            if project_id is not None and m.get("project_id") != str(project_id):
                continue
            if unassigned and m.get("project_id"):
                continue
            if feature is not None and m["feature"].casefold() != clean_feature(feature).casefold():
                continue
            if status is not None and m["status"] != status:
                continue
            out.append(m)
        return sorted(out, key=lambda m: m["created_at"], reverse=True)

    def belongs(self, mid: str | None, project_id) -> bool:
        if not mid or project_id is None:
            return False
        try:
            return self.get(mid).get("project_id") == str(project_id)
        except LookupError:
            return False

    def file(self, mid: str) -> Path:
        meta = self.get(mid)
        return self._dir(mid) / meta["file"]

    def poster(self, mid: str) -> Path:
        self.get(mid)
        return self._dir(mid) / "poster.jpg"

    def resolve(self, mid: str | None, project_id=None) -> str | None:
        """Path of a media id (for the renderer), None when empty, unknown, or (with `project_id`) another
        project's item."""
        if not mid:
            return None
        if project_id is not None and not self.belongs(mid, project_id):
            return None
        try:
            path = self.file(mid)
        except LookupError:
            return None
        return str(path) if path.is_file() else None

    # ---------- write ----------
    def add(self, filename: str, data: bytes, description: str = "", project_id: str | None = None,
            feature: str = "", status: str = "active") -> dict:
        return self.add_stream(filename, io.BytesIO(data), description, project_id, feature, status)

    def add_stream(self, filename: str, fileobj, description: str = "", project_id: str | None = None,
                   feature: str = "", status: str = "active") -> dict:
        """Copy an upload to disk chunk by chunk, stopping as soon as it passes MAX_BYTES."""
        status = clean_status(status)
        ext = Path(filename or "").suffix.lower()
        if ext not in IMAGE_EXT | VIDEO_EXT | AUDIO_EXT:
            raise MediaError("نوع الملف غير مدعوم: ارفع صورة (PNG/JPG/WEBP) أو فيديو (MP4/MOV/WEBM) أو موسيقى (MP3/M4A/WAV)")
        if not _slots.acquire(blocking=False):
            raise MediaError("فيه ملفات كتير بتترفع دلوقتي: استنى دقيقة وارفع تاني")
        try:
            return self._add_stream(filename, fileobj, description, project_id, ext, feature, status)
        finally:
            _slots.release()

    def _add_stream(self, filename: str, fileobj, description: str, project_id: str | None, ext: str,
                    feature: str = "", status: str = "active") -> dict:
        root = self.storage._path("media")
        root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(root).free < MIN_FREE:
            raise MediaError("مساحة السيرفر قربت تخلص: احذف ملفات قديمة أو كبّر المساحة قبل رفع ملفات جديدة")
        mid = uuid.uuid4().hex
        d = self._dir(mid)
        d.mkdir(parents=True, exist_ok=True)
        kind = "image" if ext in IMAGE_EXT else ("audio" if ext in AUDIO_EXT else "video")
        src = d / f"source{ext}"
        try:
            size = 0
            with src.open("wb") as out:
                while chunk := fileobj.read(CHUNK):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise MediaError("الملف أكبر من 300 ميجابايت")
                    out.write(chunk)
            if size == 0:
                raise MediaError("الملف فارغ")
            if kind == "image":
                with Image.open(src) as im:
                    im = im.convert("RGB")
                    width, height = im.size
                    im.thumbnail((540, 1200))
                    im.save(d / "poster.jpg", "JPEG", quality=85)
                duration_ms = None
            elif kind == "audio":
                width, height, duration_ms = 0, 0, _probe_audio(src)
            else:
                width, height, duration_ms = _probe_video(src, d / "poster.jpg")
        except MediaError:
            shutil.rmtree(d, ignore_errors=True)
            raise
        except Exception as exc:  # noqa: BLE001 - unreadable upload (the content, not the extension, decides)
            shutil.rmtree(d, ignore_errors=True)
            raise MediaError(f"تعذّر قراءة الملف: {exc}") from exc
        meta = {"id": mid, "kind": kind, "file": src.name, "filename": Path(filename).name[:200],
                "description": description.strip()[:300], "width": width, "height": height,
                "duration_ms": duration_ms, "created_at": time.time(), "project_id": str(project_id) if project_id else None,
                "feature": clean_feature(feature), "status": status}
        self._save(meta)
        return meta

    def update(self, mid: str, description: str | None = None, focus=None, clear_focus: bool = False,
               project_id=_KEEP, feature: str | None = None, status: str | None = None) -> dict:
        """focus = (x, y) in 0..1 of the image/video: where the video points, taps and zooms.
        project_id moves the item to another project (None = unassigned).
        feature/status: None keeps the current value; feature="" clears the feature."""
        meta = self.get(mid)
        if project_id is not _KEEP:
            meta["project_id"] = str(project_id) if project_id else None
        if description is not None:
            meta["description"] = description.strip()[:300]
        if feature is not None:
            meta["feature"] = clean_feature(feature)
        if status is not None:
            meta["status"] = clean_status(status)
        if clear_focus:
            meta["focus"] = None
        elif focus is not None:
            x, y = (float(v) for v in focus)
            if not (0 <= x <= 1 and 0 <= y <= 1):
                raise MediaError("نقطة التركيز يجب أن تكون داخل الصورة")
            meta["focus"] = [round(x, 4), round(y, 4)]
        self._save(meta)
        return meta

    def focus_of(self, mid: str | None, project_id=None):
        if not mid or (project_id is not None and not self.belongs(mid, project_id)):
            return None
        try:
            f = self.get(mid).get("focus")
        except LookupError:
            return None
        return tuple(f) if f else None

    def delete(self, mid: str) -> None:
        d = self._dir(mid)
        self.get(mid)
        for p in d.iterdir():
            p.unlink()
        d.rmdir()


def references(session, mid: str) -> list[dict]:
    """Where mid is still used: a project's logo, or a content item's picture or a video scene.
    Checked before delete so removing a screenshot never leaves a dangling id behind."""
    from sqlalchemy import select

    from app.models import BrandProfile, ContentItem

    out: list[dict] = []
    for project_id, logo, logo_light in session.execute(
            select(BrandProfile.project_id, BrandProfile.logo_media_id, BrandProfile.logo_light_media_id)):
        if mid == logo:
            out.append({"kind": "logo", "project_id": str(project_id)})
        if mid == logo_light:
            out.append({"kind": "logo_light", "project_id": str(project_id)})
    for item_id, project_id, campaign_id, status, design in session.execute(
            select(ContentItem.id, ContentItem.project_id, ContentItem.campaign_id, ContentItem.status, ContentItem.design)):
        design = design or {}
        if mid == (design.get("fields") or {}).get("image_media_id") or mid in (design.get("video_media") or []):
            out.append({"kind": "content_item", "project_id": str(project_id), "campaign_id": str(campaign_id),
                        "content_item_id": str(item_id), "status": status})
    return out


def clear_references(session, mid: str) -> int:
    """Unlink mid everywhere it's used (brand logo, a post's picture or a video scene) instead of leaving a
    dangling id behind after a forced delete. Returns how many records changed."""
    from sqlalchemy import select

    from app.models import BrandProfile, ContentItem

    changed = 0
    for brand in session.scalars(select(BrandProfile).where(
            (BrandProfile.logo_media_id == mid) | (BrandProfile.logo_light_media_id == mid))):
        if brand.logo_media_id == mid:
            brand.logo_media_id = None
        if brand.logo_light_media_id == mid:
            brand.logo_light_media_id = None
        changed += 1
    for item in session.scalars(select(ContentItem)):
        design = item.design or {}
        fields = design.get("fields") or {}
        video_media = design.get("video_media") or []
        touched = False
        if fields.get("image_media_id") == mid:
            fields = {**fields, "image_media_id": ""}
            touched = True
        if mid in video_media:
            video_media = ["" if v == mid else v for v in video_media]
            touched = True
        if touched:
            item.design = {**design, "fields": fields, "video_media": video_media}
            changed += 1
    return changed


def _probe_video(src: Path, poster: Path) -> tuple[int, int, int | None]:
    """Size as displayed (phone recordings carry a rotation flag; FFmpeg applies it when decoding) + duration."""
    from app.video.renderer import ffmpeg_exe

    proc = subprocess.run([ffmpeg_exe(), "-v", "info", "-y", "-i", str(src), "-frames:v", "1", "-vf",
                           "scale='min(540,iw)':-2", str(poster)], capture_output=True)
    if proc.returncode != 0 or not poster.is_file():
        raise MediaError(proc.stderr.decode("utf-8", "replace")[-200:])
    info = proc.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", info)
    duration = int((int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])) * 1000) if m else None
    with tempfile.TemporaryDirectory() as tmp:  # full-size first frame -> true displayed size
        full = Path(tmp) / "f.png"
        subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-i", str(src), "-frames:v", "1", str(full)],
                       capture_output=True)
        with Image.open(full) as im:
            width, height = im.size
    return width, height, duration


def _probe_audio(src: Path) -> int:
    from app.video.renderer import ffmpeg_exe

    proc = subprocess.run([ffmpeg_exe(), "-v", "info", "-i", str(src), "-f", "null", "-t", "0.1", "-"], capture_output=True)
    info = proc.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if not m or "Audio:" not in info:
        raise MediaError("لا يحتوي الملف على صوت مقروء")
    return int((int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])) * 1000)


def describe_for_ai(items: list[dict], limit: int = 30, usage: dict | None = None) -> str:
    """Compact list Claude sees: id, kind, shape and the user's description (screens only, not music).
    `usage`: how many recent posts already show each item; the least shown come first (a long library is not cut
    to the same 30 every time) and each says how often it was shown, so the model can pick what is fresh."""
    lines = []
    items = [m for m in items if m["kind"] != "audio" and is_active(m)]  # hold: never offered to Claude
    if usage:
        items = sorted(items, key=lambda m: usage.get(m["id"], 0))
    for m in items[:limit]:
        shape = "tall" if m["height"] > m["width"] * 1.2 else ("wide" if m["width"] > m["height"] * 1.2 else "square")
        dur = f", {m['duration_ms'] / 1000:.0f}s" if m.get("duration_ms") else ""
        shown = f" | shown in {usage[m['id']]} recent posts" if usage and usage.get(m["id"]) else ""
        feat = f" | feature: {m['feature']}" if m.get("feature") else ""
        lines.append(f"- {m['id']} | {m['kind']} ({shape}{dur}){feat} | {m['description'] or m['filename']}{shown}")
    return "\n".join(lines)


def assign_existing(session, lib: "MediaLibrary | None" = None) -> dict:
    """One-time, idempotent: give a project to media saved before projects were separated.

    An item is assigned when the data says whose it is: the only project that uses it (brand logo, a post's
    image or video screens), or the only project there is. Anything ambiguous stays unassigned for the user to
    decide in the media page; it is never guessed, so nothing can leak into the wrong brand.
    """
    from sqlalchemy import select

    from app.models import BrandProfile, ContentItem, Project

    lib = lib or get_library()
    pending = [m for m in lib.list() if "project_id" not in m]
    if not pending:
        return {"assigned": 0, "unassigned": 0}
    users: dict[str, set[str]] = {}
    for project_id, *logos in session.execute(
            select(BrandProfile.project_id, BrandProfile.logo_media_id, BrandProfile.logo_light_media_id)):
        for logo in logos:
            if logo:
                users.setdefault(logo, set()).add(str(project_id))
    for project_id, design in session.execute(select(ContentItem.project_id, ContentItem.design)):
        design = design or {}
        ids = [(design.get("fields") or {}).get("image_media_id"), *(design.get("video_media") or [])]
        for mid in ids:
            if mid:
                users.setdefault(mid, set()).add(str(project_id))
    projects = [str(p) for p in session.scalars(select(Project.id).where(Project.status != "deleted"))]
    assigned = unassigned = 0
    for m in pending:
        owners = users.get(m["id"], set())
        owner = next(iter(owners)) if len(owners) == 1 else (projects[0] if not owners and len(projects) == 1 else None)
        m["project_id"] = owner
        lib._save(m)
        assigned += owner is not None
        unassigned += owner is None
    return {"assigned": assigned, "unassigned": unassigned}


_lib: MediaLibrary | None = None


def get_library() -> MediaLibrary:
    global _lib
    if _lib is None:
        _lib = MediaLibrary()
    return _lib
