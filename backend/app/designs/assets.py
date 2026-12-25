"""Deterministic visual-asset selection for social templates."""
import re
from pathlib import Path

from PIL import Image, ImageOps

# words people use when they upload a logo / app icon (Arabic and English)
_LOGO_WORDS = {"logo", "logos", "icon", "favicon", "brandmark", "شعار", "الشعار", "لوجو", "اللوجو", "لوغو",
               "ايقونة", "أيقونة", "الأيقونة", "الايقونة"}
MIN_IMAGE_SIDE = 400  # smaller files are icons/stickers, not photos or screenshots for a post


def _dhash(path: str, invert: bool = False) -> int | None:
    """64-bit difference hash of an image flattened on white; None if it cannot be read."""
    try:
        with Image.open(path) as src:
            im = src.convert("RGBA")
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            gray = Image.alpha_composite(bg, im).convert("L")
            gray = ImageOps.autocontrast(gray)
            if invert:
                gray = ImageOps.invert(gray)
            small = gray.resize((9, 8), Image.Resampling.LANCZOS)
    except (OSError, ValueError):
        return None
    px = small.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def _alpha_hash(path: str) -> int | None:
    """Difference hash of the transparency mask: the same mark in another colour gives the same hash."""
    try:
        with Image.open(path) as src:
            if "A" not in src.getbands() and src.mode != "P":
                return None
            alpha = src.convert("RGBA").getchannel("A")
    except (OSError, ValueError):
        return None
    box = alpha.point(lambda v: 255 if v > 128 else 0).getbbox()
    if not box:
        return None
    px = alpha.crop(box).resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def _same_picture(logo_path: str, path: str) -> bool:
    a = _dhash(logo_path)
    if a is None:
        return False
    # also compare against the inverted picture: a light logo on a dark tile is still the logo
    for b in (_dhash(path), _dhash(path, invert=True)):
        if b is not None and bin(a ^ b).count("1") <= 10:
            return True
    return False


def looks_like_logo(item: dict, logo_path: str = "", path: str = "") -> bool:
    """True for an image that is the brand logo, a copy of it, or an icon: never a post's main picture."""
    if item.get("kind") != "image":
        return True
    words = _tokens(f"{item.get('description', '')} {item.get('filename', '')}".replace("_", " ").replace("-", " "))
    if words & _LOGO_WORDS:
        return True
    width, height = int(item.get("width") or 0), int(item.get("height") or 0)
    if width and height and min(width, height) < MIN_IMAGE_SIDE:
        return True
    if logo_path and path and Path(logo_path).is_file() and Path(path).is_file():
        if Path(logo_path).read_bytes() == Path(path).read_bytes():
            return True
        if _same_picture(logo_path, path):
            return True
        a, b = _alpha_hash(logo_path), _alpha_hash(path)
        if a is not None and b is not None and bin(a ^ b).count("1") <= 12:  # same mark, another colour
            return True
    return False


def is_light_logo(path: str) -> bool:
    """A logo drawn in white/light colours on a transparent background (made for dark backgrounds)."""
    try:
        with Image.open(path) as src:
            im = src.convert("RGBA")
            im.thumbnail((256, 256))
    except (OSError, ValueError):
        return False
    alpha = im.getchannel("A").tobytes()
    luma = im.convert("L").tobytes()
    opaque = [l for a, l in zip(alpha, luma) if a > 128]
    if not opaque or len(opaque) > 0.85 * len(alpha):  # needs real transparency around the mark
        return False
    return sum(opaque) / len(opaque) > 200


def find_light_logo(items: list[dict], logo_path: str, resolve) -> str | None:
    """The project's white logo when the user uploaded one but did not pick it in the brand settings."""
    for m in items:
        if m.get("status") == "hold":  # retired material: never picked automatically
            continue
        path = resolve(m.get("id")) or ""
        if not (m.get("kind") == "image" and path and path != logo_path and is_light_logo(path)):
            continue
        a, b = _alpha_hash(logo_path), _alpha_hash(path)
        same_mark = a is not None and b is not None and bin(a ^ b).count("1") <= 12
        if same_mark or looks_like_logo({**m, "width": 0, "height": 0}, logo_path, path):
            return m["id"]
    return None


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[^\W_]+", (text or "").casefold()) if len(t) > 2}


USED_PENALTY = 14  # per recent post already showing the picture: one shared word (20) still wins over 1 use


def choose_best_image(items: list[dict], content_text: str, template_key: str,
                      usage: dict | None = None) -> dict | None:
    """Choose a relevant image conservatively; return None when there is no useful signal.
    `usage`: how many recent posts already show each image, so among relevant pictures the one the feed has not
    shown lately wins (otherwise the same best match is on every post)."""
    images = [m for m in items if m.get("kind") == "image" and m.get("id") and m.get("status") != "hold"]
    if not images:
        return None
    wanted = _tokens(content_text)
    vertical = template_key == "announcement_story"
    scored: list[tuple[int, float, dict]] = []
    usage = usage or {}
    for item in images:
        words = _tokens(f"{item.get('description', '')} {item.get('filename', '')}")
        relevance = len(wanted & words)
        if relevance == 0 and len(images) > 1:
            continue  # no shared word: no signal that this picture belongs to the post
        score = relevance * 20 - USED_PENALTY * int(usage.get(item["id"], 0))
        width, height = int(item.get("width") or 0), int(item.get("height") or 0)
        if width and height:
            ratio = height / width
            if vertical and ratio >= 1.15:
                score += 8
            elif not vertical and 0.75 <= ratio <= 1.4:
                score += 4
        if item.get("focus"):
            score += 1
        scored.append((score, float(item.get("created_at") or 0), item))
    if not scored:
        return None
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return scored[0][2]
