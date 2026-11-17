"""Text, easing and transition helpers for the video renderer: emphasis (*word*), animated stats,
line-by-line reveal, the logo, easing curves, and the scene-change transitions."""
import re

from PIL import Image, ImageDraw, ImageFilter


def _ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def _sentence(text: str) -> str:
    """End each scene with punctuation so a one-take narration pauses naturally between scenes."""
    text = text.strip()
    return text if text[-1:] in ".!?؟!…،:;" else text + "."


def _scene_seconds(text: str) -> float:
    """Silent scenes: long enough to read, short enough to keep the pace."""
    return max(2.0, min(4.0, 1.3 + 0.045 * len(text)))


TRANSITION = 0.3  # seconds of zoom-through crossfade at each scene change
EMPH = re.compile(r"\*([^*]+)\*")
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
_PUNCT = ".,!?؟،:;…«»\"'()"


def _bare(word: str) -> str:
    return word.strip(_PUNCT)


def parse_emphasis(text: str) -> tuple[str, set[str]]:
    """'وفّر *ساعات* أسبوعيًا' -> ('وفّر ساعات أسبوعيًا', {'ساعات'}). Marked words are drawn in the accent colour."""
    words = {_bare(x) for span in EMPH.findall(text) for x in span.split()}
    return text.replace("*", "").strip(), {x for x in words if x}


def parse_stat(spec: str):
    """'+80%|أسرع في التوثيق' -> (prefix '+', 80.0, decimals 0, suffix '%', label, arabic_digits) or None."""
    if not spec or "|" not in spec:
        value, label = (spec or "").strip(), ""
    else:
        value, label = (x.strip() for x in spec.split("|", 1))
    m = re.search(r"\d+(?:[.,٫]\d+)?", value.translate(_AR_DIGITS))
    if not value or not m:
        return None
    num = m.group(0).replace(",", ".")
    return (value.translate(_AR_DIGITS)[: m.start()], float(num), len(num.split(".")[1]) if "." in num else 0,
            value.translate(_AR_DIGITS)[m.end():], label, any(c in "٠١٢٣٤٥٦٧٨٩" for c in value))


def _stat_text(stat, p: float) -> str:
    prefix, target, decimals, suffix, _, arabic = stat
    v = target * p
    txt = f"{v:.{decimals}f}" if decimals else f"{int(round(v)):,}" if target >= 10000 else f"{int(round(v))}"
    if arabic:
        txt = txt.translate(str.maketrans("0123456789.,", "٠١٢٣٤٥٦٧٨٩٫٬"))
    return f"{prefix}{txt}{suffix}"


def load_logo(path: str, max_w: int, max_h: int) -> Image.Image | None:
    """Logo fitted into max_w x max_h; logos without transparency get rounded corners so they look like a badge."""
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
    except Exception:  # noqa: BLE001 - a broken logo must not break the video
        return None
    im.thumbnail((max_w, max_h), Image.LANCZOS)
    if im.getchannel("A").getextrema()[0] == 255:  # fully opaque
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width - 1, im.height - 1), int(min(im.size) * 0.18), fill=255)
        im.putalpha(mask)
    shadow = Image.new("RGBA", (im.width + 40, im.height + 40), (0, 0, 0, 0))
    a = Image.new("L", shadow.size, 0)
    a.paste(im.getchannel("A").point(lambda v: int(v * 0.45)), (20, 26))
    shadow.putalpha(a.filter(ImageFilter.GaussianBlur(10)))
    shadow.alpha_composite(im, (20, 20))
    return shadow


def _stack(top: Image.Image, bottom: Image.Image, gap: int) -> Image.Image:
    out = Image.new("RGBA", (max(top.width, bottom.width), top.height + gap + bottom.height), (0, 0, 0, 0))
    out.alpha_composite(top, ((out.width - top.width) // 2, 0))
    out.alpha_composite(bottom, ((out.width - bottom.width) // 2, top.height + gap))
    return out


def _line_bands(layer: Image.Image) -> list[tuple[int, int]]:
    """Vertical extents of the text lines in a text layer (rows that have ink, small gaps merged)."""
    alpha = layer.getchannel("A")
    w, h = alpha.size
    rows = alpha.resize((max(1, w // 8), h)).point(lambda v: 255 if v > 90 else 0)
    ink = [any(rows.crop((0, y, rows.width, y + 1)).tobytes()) for y in range(h)]
    bands, start, gap = [], None, 0
    for y, on in enumerate(ink):
        if on:
            if start is None:
                start = y
            gap = 0
        elif start is not None:
            gap += 1
            if gap > max(6, h // 60):
                bands.append((start, y - gap + 1))
                start, gap = None, 0
    if start is not None:
        bands.append((start, h))
    return [b for b in bands if b[1] - b[0] > 6]


def reveal_lines(layer: Image.Image, t: float, rtl: bool, cache: dict, per_line: float = 0.16,
                 each: float = 0.5) -> Image.Image:
    """Kinetic text: each line sweeps in from the reading side and rises into place, one after another."""
    key = id(layer)
    bands = cache.get(key)
    if bands is None:
        bands = cache[key] = _line_bands(layer) or [(0, layer.height)]
    if t >= per_line * (len(bands) - 1) + each:
        return layer
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    w = layer.width
    feather = max(24, w // 10)
    for j, (y0, y1) in enumerate(bands):
        pad = (y1 - y0) // 3
        a, b = max(0, y0 - pad), min(layer.height, y1 + pad)
        p = _ease_out(max(0.0, min(1.0, (t - j * per_line) / each)))
        if p <= 0:
            continue
        band = layer.crop((0, a, w, b))
        if p < 1:
            edge = int((w + feather) * p)
            ramp = Image.linear_gradient("L").rotate(90 if rtl else -90, expand=True).resize((feather, b - a))
            mask = Image.new("L", (w, b - a), 0)
            if rtl:  # Arabic: revealed from the right edge leftwards
                mask.paste(255, (max(0, w - edge + feather), 0, w, b - a))
                mask.paste(ramp, (w - edge, 0))
            else:
                mask.paste(255, (0, 0, max(0, edge - feather), b - a))
                mask.paste(ramp, (edge - feather, 0))
            band.putalpha(Image.composite(band.getchannel("A"), Image.new("L", band.size, 0), mask))
        dy = int((1 - p) * (y1 - y0) * 0.35)
        out.alpha_composite(band, (0, a + dy))
    return out


def _mix(a, b, k: float):
    return tuple(int(x + (y - x) * k) for x, y in zip(a, b))


def _ease_back(t: float) -> float:
    """Ease-out with a small overshoot (spring feel) for the phone entrance."""
    t = max(0.0, min(1.0, t))
    c = 1.4
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _transition(kind: str, prev: Image.Image, cur: Image.Image, x: float, w: int, h: int, rtl: bool) -> Image.Image:
    """Blend the previous scene's last frame into the new scene; x goes 0 -> 1 over the transition."""
    a = _ease_out(x)
    if kind == "fade":
        return Image.blend(prev, cur, _smooth(x))
    if kind == "slide":  # the new scene pushes the old one out (towards reading direction)
        off = int((1 - a) * w) * (-1 if rtl else 1)
        out = Image.new("RGB", (w, h))
        out.paste(prev, (off + (w if rtl else -w), 0))
        out.paste(cur, (off, 0))
        return out
    if kind == "punch":  # white flash + the new frame settling from a zoom
        z = 1 + 0.12 * (1 - a)
        big = cur.resize((int(w * z), int(h * z)), Image.BILINEAR)
        ox, oy = (big.width - w) // 2, (big.height - h) // 2
        frame = big.crop((ox, oy, ox + w, oy + h))
        return Image.blend(Image.new("RGB", (w, h), (255, 255, 255)), frame, min(1.0, 0.35 + a))
    zoom = 1 + 0.08 * a  # "zoom": zoom-through crossfade
    big = prev.resize((int(w * zoom), int(h * zoom)), Image.BILINEAR)
    ox, oy = (big.width - w) // 2, (big.height - h) // 2
    return Image.blend(big.crop((ox, oy, ox + w, oy + h)), cur, a)


def parse_compare(spec: str):
    """'تفريغ يدوي 3 ساعات|مستند جاهز في دقيقة' -> (before, after) or None."""
    if not spec or "|" not in spec:
        return None
    a, b = (x.strip() for x in spec.split("|", 1))
    return (a, b) if a and b else None
