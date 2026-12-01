"""Pure-Python renderer (Pillow). Needs no browser, so it always works where the backend runs.

Mirrors the three HTML templates closely enough for publishing. Arabic is shaped with
libraqm when Pillow has it, otherwise with arabic-reshaper + python-bidi.
"""
import io
import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, features

from app.designs.provider import DesignRequest, DesignResult
from app.designs.registry import REGISTRY

FONTS_DIR = Path(__file__).parent / "fonts"  # drop e.g. Tajawal-Regular.ttf / Tajawal-Bold.ttf here
DARK = "#0b1f1d"
INK = "#1a1a1a"
PAPER = "#f6f1e8"

_WIN = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_REGULAR = [
    _WIN / "segoeui.ttf", _WIN / "tahoma.ttf", _WIN / "arial.ttf",
    Path("/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
]
_BOLD = [
    _WIN / "segoeuib.ttf", _WIN / "tahomabd.ttf", _WIN / "arialbd.ttf",
    Path("/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
]


def _font_path(bold: bool) -> str | None:
    custom = os.environ.get("DESIGN_FONT_BOLD" if bold else "DESIGN_FONT")
    if custom and Path(custom).is_file():
        return custom
    if FONTS_DIR.is_dir():
        files = sorted(p for p in FONTS_DIR.iterdir() if p.suffix.lower() in (".ttf", ".otf"))
        picked = [p for p in files if ("bold" in p.name.lower()) == bold] or files
        if picked:
            return str(picked[0])
    for p in _BOLD if bold else _REGULAR:
        if p.is_file():
            return str(p)
    return None


HAS_RAQM = features.check("raqm")
_FONTS_FOUND: bool | None = None


def _use_raqm() -> bool:
    """raqm shapes Arabic only with a real TrueType font. Without one (a bare server or CI image with no
    Arabic font) Pillow's built-in font uses the basic layout, so text must be pre-shaped instead,
    otherwise drawing raises "setting text direction ... is not supported without libraqm"."""
    global _FONTS_FOUND
    if not HAS_RAQM:
        return False
    if _FONTS_FOUND is None:
        _FONTS_FOUND = _font_path(False) is not None and _font_path(True) is not None
    return _FONTS_FOUND

_cache: dict[tuple[bool, int, bool], ImageFont.FreeTypeFont] = {}


def _font(size: int, bold: bool):
    raqm = _use_raqm()
    key = (bold, size, raqm)
    if key not in _cache:
        path = _font_path(bold)
        # Without raqm the text is pre-shaped by arabic-reshaper/bidi, so the font must not reorder it again.
        engine = ImageFont.Layout.RAQM if raqm else ImageFont.Layout.BASIC
        _cache[key] = ImageFont.truetype(path, size, layout_engine=engine) if path else ImageFont.load_default(size)
    return _cache[key]


def _shape(text: str, rtl: bool) -> tuple[str, dict]:
    """Return text ready to draw + extra draw kwargs."""
    if _use_raqm():
        return text, ({"direction": "rtl", "language": "ar"} if rtl else {})
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
    except ImportError:
        return text, {}
    return get_display(arabic_reshaper.reshape(text), base_dir="R" if rtl else "L"), {}


def _rgb(color: str, fallback: str) -> tuple[int, int, int]:
    try:
        return Image.new("RGB", (1, 1), color).getpixel((0, 0))
    except (ValueError, TypeError):
        return Image.new("RGB", (1, 1), fallback).getpixel((0, 0))


def _paste_media(canvas: Image.Image, path: str, box: tuple[int, int, int, int], radius: int = 24,
                 focus: tuple[float, float] | None = None, scrim: bool = True) -> None:
    """Crop a library image to a stable card without failing the design if it is unavailable."""
    if not path or not Path(path).is_file():
        return
    try:
        with Image.open(path) as source:
            image = ImageOps.fit(source.convert("RGB"), (box[2] - box[0], box[3] - box[1]),
                                 method=Image.Resampling.LANCZOS, centering=focus or (0.5, 0.5))
        if scrim:
            overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            for y in range(image.height):
                alpha = int(115 * max(0.0, min(1.0, (y / max(1, image.height) - 0.35) / 0.65)))
                od.line((0, y, image.width, y), fill=(0, 0, 0, alpha))
            image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
        mask = Image.new("L", image.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, image.width, image.height), radius=radius, fill=255)
        canvas.paste(image, (box[0], box[1]), mask)
    except (OSError, ValueError):
        return


def _luma(img: Image.Image) -> float:
    return sum(img.convert("L").resize((16, 16)).tobytes()) / 256


def pick_logo(dark_background: bool, logo: str, light: str = "") -> str:
    """The white logo on dark backgrounds, the normal one on light backgrounds."""
    if dark_background and light and Path(light).is_file():
        return light
    return logo


def _shadow(canvas: Image.Image, box: tuple[int, int, int, int], radius: int, blur: int = 28,
            offset: int = 14, alpha: int = 90) -> None:
    """Soft drop shadow under a card/phone, so it sits above the background instead of being glued to it."""
    pad = blur * 3
    w, h = box[2] - box[0], box[3] - box[1]
    layer = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle((pad, pad, pad + w, pad + h), radius=radius, fill=(0, 0, 0, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    canvas.paste(layer, (box[0] - pad, box[1] - pad + offset), layer)


def is_portrait_screen(path: str) -> bool:
    """A phone screenshot (tall image): shown inside a phone frame instead of a cropped tile."""
    try:
        with Image.open(path) as im:
            return im.height / max(1, im.width) >= 1.4
    except (OSError, ValueError):
        return False


def phone_box(area: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """The largest phone (9:19.5) that fits in `area`, centred."""
    aw, ah = area[2] - area[0], area[3] - area[1]
    pw = min(aw, int(ah / 2.05))
    ph = int(pw * 2.05)
    x0 = area[0] + (aw - pw) // 2
    y0 = area[1] + (ah - ph) // 2
    return (x0, y0, x0 + pw, y0 + ph)


def _paste_phone(canvas: Image.Image, path: str, box: tuple[int, int, int, int],
                 focus: tuple[float, float] | None = None) -> None:
    """App screenshot inside a phone: dark bezel, rounded screen, soft shadow. Top of the screen is kept."""
    if not path or not Path(path).is_file():
        return
    try:
        w, h = box[2] - box[0], box[3] - box[1]
        r = int(w * 0.16)
        _shadow(canvas, box, r, blur=max(12, int(w * 0.07)), offset=max(6, int(w * 0.04)), alpha=110)
        body = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(body)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=(17, 20, 24, 255))
        d.rounded_rectangle((2, 2, w - 3, h - 3), radius=r - 2, outline=(70, 76, 84, 255), width=max(2, w // 160))
        bezel = max(6, int(w * 0.035))
        sw, sh = w - 2 * bezel, h - 2 * bezel
        with Image.open(path) as source:
            fy = focus[1] if focus else 0.0  # screenshots: keep the top (app header) unless a focus is set
            screen = ImageOps.fit(source.convert("RGB"), (sw, sh), method=Image.Resampling.LANCZOS,
                                  centering=(focus[0] if focus else 0.5, fy))
        mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, sw - 1, sh - 1), radius=max(4, r - bezel), fill=255)
        body.paste(screen, (bezel, bezel), mask)
        notch_w, notch_h = int(w * 0.28), max(8, int(w * 0.055))
        d.rounded_rectangle(((w - notch_w) // 2, bezel + int(w * 0.02), (w + notch_w) // 2, bezel + int(w * 0.02) + notch_h),
                            radius=notch_h // 2, fill=(17, 20, 24, 255))
        canvas.paste(body, (box[0], box[1]), body)
    except (OSError, ValueError):
        return


def _paste_card(canvas: Image.Image, path: str, box: tuple[int, int, int, int], radius: int,
                focus: tuple[float, float] | None = None) -> None:
    """Photo/landscape image as a clean card with a soft shadow and a thin light border."""
    _shadow(canvas, box, radius, blur=max(10, (box[2] - box[0]) // 18), offset=max(5, (box[2] - box[0]) // 40))
    _paste_media(canvas, path, box, radius, focus, scrim=False)
    ImageDraw.Draw(canvas, "RGBA").rounded_rectangle(box, radius=radius, outline=(255, 255, 255, 70), width=2)


def _paste_logo(canvas: Image.Image, path: str, position: str, scale: float = 1.0, light: str = "") -> None:
    """Paste the logo in its corner. On a dark spot it uses the white logo; with no white logo, a dark
    logo gets a soft light plate behind it so it never disappears into the background."""
    if not (path and Path(path).is_file()) and not (light and Path(light).is_file()):
        return
    try:
        box_w, box_h = int(170 * scale), int(90 * scale)
        pad = max(24, int(42 * scale))
        x0 = pad if position.endswith("left") else canvas.width - pad - box_w
        y0 = pad if position.startswith("top") else canvas.height - pad - box_h
        spot_dark = _luma(canvas.crop((x0, y0, x0 + box_w, y0 + box_h))) < 120
        chosen = pick_logo(spot_dark, path, light) if path and Path(path).is_file() else light
        with Image.open(chosen) as source:
            logo = source.convert("RGBA")
            logo.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
        x = pad if position.endswith("left") else canvas.width - pad - logo.width
        y = pad if position.startswith("top") else canvas.height - pad - logo.height
        visible = [p for p in zip(logo.getchannel("A").tobytes(), logo.convert("L").tobytes()) if p[0] > 128]
        logo_dark = bool(visible) and sum(l for _, l in visible) / len(visible) < 110
        if spot_dark and logo_dark:
            m = max(10, int(14 * scale))
            plate = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            ImageDraw.Draw(plate).rounded_rectangle((x - m, y - m, x + logo.width + m, y + logo.height + m),
                                                    radius=max(12, int(18 * scale)), fill=(255, 255, 255, 235))
            canvas.paste(plate, (0, 0), plate)
        canvas.paste(logo, (x, y), logo)
    except (OSError, ValueError):
        return


@dataclass
class Block:
    text: str
    size: int
    bold: bool = False
    color: tuple = (255, 255, 255)
    alpha: float = 1.0
    line_height: float = 1.3
    pill: tuple | None = None  # background colour -> drawn as a rounded label
    pad: tuple[int, int] = (0, 0)  # (vertical, horizontal) padding inside the pill
    radius: int = 999
    align: str = "start"  # start | center
    margin_top: int = 0
    full: bool = False  # card spanning the whole text column (not hugging the text)


class _Canvas:
    def __init__(self, img: Image.Image, rtl: bool, left: int, right: int):
        self.img, self.rtl, self.left, self.right = img, rtl, left, right
        self.draw = ImageDraw.Draw(img, "RGBA")

    def _width(self, text: str, font) -> float:
        shaped, kw = _shape(text, self.rtl)
        return self.draw.textlength(shaped, font=font, **kw)

    def lines(self, b: Block, scale: float) -> tuple[list[str], object]:
        font = _font(max(12, int(b.size * scale)), b.bold)
        limit = self.right - self.left - 2 * b.pad[1]
        out: list[str] = []
        for para in b.text.split("\n"):
            cur = ""
            for word in para.split():
                trial = f"{cur} {word}".strip()
                if cur and self._width(trial, font) > limit:
                    out.append(cur)
                    cur = word
                else:
                    cur = trial
            if cur:
                out.append(cur)
        return out, font

    def height(self, b: Block, scale: float) -> int:
        if not b.text.strip():
            return 0
        lines, font = self.lines(b, scale)
        return int(len(lines) * font.size * b.line_height + 2 * b.pad[0] * scale) + int(b.margin_top * scale)

    def paint(self, b: Block, top: int, scale: float) -> None:
        if not b.text.strip():
            return
        lines, font = self.lines(b, scale)
        top += int(b.margin_top * scale)
        lh = font.size * b.line_height
        pv, ph = int(b.pad[0] * scale), int(b.pad[1] * scale)
        widths = [self._width(l, font) for l in lines]
        box_w = (self.right - self.left) if b.full else int(max(widths)) + 2 * ph
        if b.align == "center":
            x0 = (self.left + self.right - box_w) // 2
        elif self.rtl:
            x0 = self.right - box_w
        else:
            x0 = self.left
        if b.pill:
            box_h = int(len(lines) * lh) + 2 * pv
            r = min(int(b.radius * scale), box_h // 2)
            self.draw.rounded_rectangle((x0, top, x0 + box_w, top + box_h), radius=r, fill=b.pill)
        fill = (*b.color, int(255 * b.alpha))
        for i, (line, w) in enumerate(zip(lines, widths)):
            shaped, kw = _shape(line, self.rtl)
            inner_w = box_w - 2 * ph
            if b.align == "center":
                x = x0 + ph + (inner_w - w) / 2
            elif self.rtl:
                x = x0 + ph + inner_w - w
            else:
                x = x0 + ph
            y = top + pv + i * lh + lh / 2
            self.draw.text((x, y), shaped, font=font, fill=fill, anchor="lm", **kw)


def _gradient(w: int, h: int, start, end, diagonal: bool) -> Image.Image:
    mask = Image.new("L", (2, 2))
    mask.putdata([0, 128, 128, 255] if diagonal else [0, 0, 255, 255])
    mask = mask.resize((w, h), Image.BILINEAR)
    return Image.composite(Image.new("RGB", (w, h), end), Image.new("RGB", (w, h), start), mask)


def _space_between(c: _Canvas, groups: list[list[Block]], top: int, bottom: int) -> None:
    """CSS flex column + justify-content:space-between; shrinks text until everything fits."""
    scale = 1.0
    while True:
        heights = [sum(c.height(b, scale) for b in g) for g in groups]
        if sum(heights) <= bottom - top or scale < 0.4:
            break
        scale *= 0.92
    gap = max(0, (bottom - top - sum(heights)) / max(1, len(groups) - 1))
    y = float(top)
    for g, h in zip(groups, heights):
        yy = y
        for b in g:
            c.paint(b, int(yy), scale)
            yy += c.height(b, scale)
        y += h + gap


class PillowRenderer:
    name = "pillow"

    def render(self, req: DesignRequest) -> DesignResult:
        if req.output_size:
            return self.render_platform(req)
        spec = REGISTRY[req.template_key]
        w, h = spec.width, spec.height
        v = {k: (req.values.get(k) or "").strip() for k in ("headline", "price", "description", "cta")}
        extra = {k: (req.values.get(k) or "").strip() for k in ("eyebrow", "before", "after", "step_1", "step_2", "step_3", "footer")}
        primary, secondary = _rgb(req.primary_color, "#0F766E"), _rgb(req.secondary_color, "#F59E0B")
        white, ink, dark = (255, 255, 255), _rgb(INK, INK), _rgb(DARK, DARK)
        brand = "" if req.logo else (req.brand_name or "")

        if req.template_key in ("problem_solution_square", "steps_square"):
            # same top-to-bottom flow as the platform variants, so text never runs into the picture
            return self.render_platform(replace(req, output_size=(w, h), with_cta=True))
        if req.template_key == "quote_square":
            img = Image.new("RGB", (w, h), _rgb(PAPER, PAPER))
            c = _Canvas(img, req.rtl, 100, w - 100)
            blocks = [
                Block(v["headline"], 120, True, ink, line_height=1.3),
                Block(v["description"], 48, False, ink, line_height=1.5, margin_top=50),
                Block(v["cta"], 46, True, primary, margin_top=50),
            ]
            scale = 1.0
            while sum(c.height(b, scale) for b in blocks) > h - 320 and scale > 0.4:
                scale *= 0.92
            y = (h - sum(c.height(b, scale) for b in blocks)) / 2
            for b in blocks:
                c.paint(b, int(y), scale)
                y += c.height(b, scale)
            c.paint(Block(brand, 36, False, ink, alpha=0.7), h - 60 - int(36 * 1.3), 1.0)
        elif req.template_key == "announcement_story":
            img = _gradient(w, h, primary, dark, diagonal=False)
            _paste_media(img, req.image_path, (90, 230, 990, 720), 30)
            c = _Canvas(img, req.rtl, 90, w - 90)
            _space_between(c, [
                [Block(brand, 48, alpha=0.85)],
                [Block(v["headline"], 140, True, line_height=1.25),
                 Block(v["description"], 54, alpha=0.9, line_height=1.5, margin_top=50)],
                [Block(v["cta"], 64, True, ink, line_height=1.2, pill=secondary, pad=(30, 90), align="center")],
            ], 140, h - 140)
        else:  # offer_square
            img = _gradient(w, h, primary, dark, diagonal=True)
            _paste_media(img, req.image_path, (70, 80, 300, 310), 24)
            c = _Canvas(img, req.rtl, 90, w - 90)
            groups = [
                [Block(brand, 40, alpha=0.85)],
                [Block(v["headline"], 110, True, line_height=1.25),
                 Block(v["description"], 44, alpha=0.9, line_height=1.5, margin_top=24)],
            ]
            if v["price"]:
                groups.append([Block(v["price"], 90, True, ink, line_height=1.2, pill=secondary, pad=(10, 50), radius=24)])
            groups.append([Block(v["cta"], 52, True, primary, line_height=1.2, pill=white, pad=(22, 64))])
            _space_between(c, groups, 90, h - 90)

        _paste_logo(img, req.logo, req.logo_position, min(w, h) / 1080, req.logo_light)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return DesignResult(png=buf.getvalue(), width=w, height=h)

    def render_platform(self, req: DesignRequest) -> DesignResult:
        """Responsive social composition: layout changes with the target canvas, not only crop.

        Laid out top to bottom so nothing overlaps: logo corner -> header (brand/eyebrow) -> image ->
        content. Each block starts where the previous one really ends (a two-line headline pushes the
        description down), and the content shrinks until it fits above the bottom margin."""
        w, h = req.output_size or (1080, 1080)
        v = {k: (req.values.get(k) or "").strip() for k in ("headline", "price", "description", "cta")}
        extra = {k: (req.values.get(k) or "").strip() for k in ("eyebrow", "before", "after", "step_1", "step_2", "step_3", "footer")}
        primary, secondary = _rgb(req.primary_color, "#0F766E"), _rgb(req.secondary_color, "#F59E0B")
        white, ink, dark = (255, 255, 255), _rgb(INK, INK), _rgb(DARK, DARK)
        brand = "" if req.logo else (req.brand_name or "")
        vertical = h > w * 1.15
        wide = w > h * 1.35
        margin = max(48, int(min(w, h) * (0.07 if not wide else 0.055)))
        scale = min(w, h) / 1080
        title_size = max(42, int((98 if vertical else 76 if wide else 88) * scale))
        body_size = max(24, int((38 if vertical else 30) * scale))
        small = max(18, int(24 * scale))
        gap = max(16, int(28 * scale))
        key = req.template_key

        if key == "steps_square":
            img = Image.new("RGB", (w, h), primary)
            text, muted = white, (214, 231, 227)
        elif key == "problem_solution_square":
            img = Image.new("RGB", (w, h), (245, 247, 245))
            text, muted = ink, _rgb("#62706C", "#62706C")
        else:
            img = _gradient(w, h, primary, dark, diagonal=not vertical)
            text, muted = white, (226, 236, 233)

        # space the logo occupies (same numbers as _paste_logo)
        logo_on = bool((req.logo and Path(req.logo).is_file()) or (req.logo_light and Path(req.logo_light).is_file()))
        logo_pos = req.logo_position or "top_right"
        logo_band = max(24, int(42 * scale)) + int(90 * scale) + int(14 * scale)
        top = logo_band if logo_on and logo_pos.startswith("top") else margin
        bottom = h - (logo_band if logo_on and logo_pos.startswith("bottom") else margin)
        # the same safe areas as the HTML renderer: a story's own bars (profile, reply box) cover its top and bottom,
        # and the profile grid shows only the middle 3:4 of a reel cover
        from app.designs.pro_templates import COVER_SAFE, SAFE_BOTTOM, SAFE_TOP

        if req.platform == "reel_cover":
            top, bottom = max(top, int(h * COVER_SAFE)), min(bottom, h - int(h * COVER_SAFE))
        elif h >= w * 1.7:
            top, bottom = max(top, int(h * SAFE_TOP)), min(bottom, h - int(h * SAFE_BOTTOM))

        header = [Block(brand, small + 8, True, primary if key == "problem_solution_square" else text)]
        if key in ("steps_square", "problem_solution_square"):
            header.append(Block(extra["eyebrow"], small, False, muted, margin_top=6))

        has_image = bool(req.image_path and Path(req.image_path).is_file())
        phone = has_image and is_portrait_screen(req.image_path)
        left, right = margin, w - margin
        hdr_left, hdr_right, hdr_top = left, right, top
        image_box = None
        side_image = has_image and (wide or (phone and not vertical))
        if has_image:
            radius = max(18, int(22 * scale))
            on_left = not logo_pos.endswith("left")  # the picture goes on the side away from the logo
            if side_image:  # a column beside the text: wide canvases, and phone screenshots on square/portrait
                col_w = int(w * (.30 if wide else .36))
                x0 = margin if on_left else w - margin - col_w
                area = (x0, margin, x0 + col_w, h - margin)
                image_box = phone_box(area) if phone else area
                if on_left:
                    left = hdr_left = area[2] + gap
                else:
                    right = hdr_right = area[0] - gap
            elif vertical:  # a band under the header (a centred phone for screenshots)
                hh = sum(_Canvas(img, req.rtl, left, right).height(b, 1.0) for b in header)
                itop = top + (hh + gap if hh else 0)
                band = (margin, itop, w - margin, itop + int(h * (.42 if phone else .26)))
                image_box = phone_box(band) if phone else band
            else:  # square-ish photo: a card in the top corner opposite the logo
                side = int(min(w, h) * .28)
                x0 = margin if on_left else w - margin - side
                image_box = (x0, margin, x0 + side, margin + side)
                if on_left:
                    hdr_left = image_box[2] + gap
                else:
                    hdr_right = image_box[0] - gap
                hdr_top = margin if not (logo_on and logo_pos.startswith("top")) else top
            if phone:
                _paste_phone(img, req.image_path, image_box, req.image_focus)
            else:
                _paste_card(img, req.image_path, image_box, radius, req.image_focus)

        hc = _Canvas(img, req.rtl, hdr_left, hdr_right)
        y = hdr_top
        for b in header:
            hc.paint(b, int(y), 1.0)
            y += hc.height(b, 1.0)
        content_top = int(y) + (gap if y > hdr_top else 0)
        if image_box and not side_image:
            content_top = max(content_top, image_box[3] + gap)
        content_top = max(content_top, top)

        c = _Canvas(img, req.rtl, left, right)
        pill_size = max(20, int(body_size * .9))
        pad = (max(14, int(18 * scale)), max(18, int(24 * scale)))
        if key == "steps_square":
            steps = [Block(f"{i + 1}  {extra[k]}", pill_size, True, white, line_height=1.25, pill=(*secondary, 235),
                           pad=pad, margin_top=0 if i == 0 else int(16 * scale), radius=int(22 * scale), full=True)
                     for i, k in enumerate(("step_1", "step_2", "step_3"))]
            groups = [[Block(v["headline"], title_size, True, white, line_height=1.18)], steps]
            if v["cta"]:  # every size, as the HTML renderer draws it: the button is part of the post
                groups.append([Block(v["cta"], body_size + 2, True, primary, pill=white, pad=(16, 34))])
        elif key == "problem_solution_square":
            groups = [
                [Block(v["headline"], title_size, True, ink, line_height=1.18),
                 Block(v["description"], body_size, False, _rgb("#65726E", "#65726E"), line_height=1.4, margin_top=18)],
                [Block("قبل\n" + extra["before"], pill_size, True, _rgb("#4E5D58", "#4E5D58"), line_height=1.3,
                       pill=_rgb("#E7EBE9", "#E7EBE9"), pad=pad, radius=int(22 * scale), full=True),
                 Block("بعد\n" + extra["after"], pill_size, True, white, line_height=1.3, pill=primary, pad=pad,
                       margin_top=int(16 * scale), radius=int(22 * scale), full=True)],
            ]
            if v["cta"]:
                groups.append([Block(v["cta"], body_size + 2, True, ink, pill=secondary, pad=(16, 34))])
        else:
            groups = [[Block(v["headline"], title_size, True, white, line_height=1.2),
                       Block(v["description"], body_size, alpha=.9, line_height=1.4, margin_top=18)]]
            if v["price"]:
                groups.append([Block(v["price"], max(42, int(76 * scale)), True, ink, pill=secondary, pad=(10, 34), radius=20)])
            groups.append([Block(v["cta"], body_size + 4, True, primary, pill=white, pad=(16, 34))])
        _space_between(c, groups, content_top, bottom)

        _paste_logo(img, req.logo, logo_pos, scale, req.logo_light)
        buf = io.BytesIO(); img.save(buf, "PNG", optimize=True)
        return DesignResult(png=buf.getvalue(), width=w, height=h)


def diagnostics() -> dict:
    return {
        "python": sys.executable,
        "raqm": HAS_RAQM,
        "font_regular": _font_path(False),
        "font_bold": _font_path(True),
    }
