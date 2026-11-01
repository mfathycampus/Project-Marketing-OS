"""Pure-Python renderer (Pillow). Needs no browser, so it always works where the backend runs.

Mirrors the three HTML templates closely enough for publishing. Arabic is shaped with
libraqm when Pillow has it, otherwise with arabic-reshaper + python-bidi.
"""
import io
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, features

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


def _paste_logo(canvas: Image.Image, path: str, position: str, scale: float = 1.0) -> None:
    if not path or not Path(path).is_file():
        return
    try:
        with Image.open(path) as source:
            logo = source.convert("RGBA")
            logo.thumbnail((int(170 * scale), int(90 * scale)), Image.Resampling.LANCZOS)
        pad = max(24, int(42 * scale))
        x = pad if position.endswith("left") else canvas.width - pad - logo.width
        y = pad if position.startswith("top") else canvas.height - pad - logo.height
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
        box_w = int(max(widths)) + 2 * ph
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

        if req.template_key == "problem_solution_square":
            img = Image.new("RGB", (w, h), (245, 247, 245))
            _paste_media(img, req.image_path, (72, 70, 332, 250), 22)
            c = _Canvas(img, req.rtl, 72, w - 72)
            c.paint(Block(brand, 34, True, primary), 70, 1.0)
            c.paint(Block(extra["eyebrow"], 24, False, _rgb("#62706C", "#62706C"), margin_top=10), 112, 1.0)
            c.paint(Block(v["headline"], 78, True, ink, line_height=1.18, margin_top=70), 150, 1.0)
            c.paint(Block(v["description"], 31, False, _rgb("#65726E", "#65726E"), line_height=1.45, margin_top=20), 440, 1.0)
            c.paint(Block("قبل\n" + extra["before"], 29, True, _rgb("#4E5D58", "#4E5D58"), line_height=1.35, pill=_rgb("#E7EBE9", "#E7EBE9"), pad=(24, 22)), 590, .8)
            c.paint(Block("بعد\n" + extra["after"], 29, True, white, line_height=1.35, pill=primary, pad=(24, 22)), 785, .8)
            c.paint(Block(v["cta"], 31, True, ink, pill=secondary, pad=(18, 30), align="center"), 930, .9)
            c.paint(Block(extra["footer"], 21, False, _rgb("#6A7772", "#6A7772")), 1000, 1.0)
        elif req.template_key == "steps_square":
            img = Image.new("RGB", (w, h), primary)
            _paste_media(img, req.image_path, (72, 70, 312, 220), 20)
            c = _Canvas(img, req.rtl, 72, w - 72)
            c.paint(Block(brand, 34, True, white), 70, 1.0)
            c.paint(Block(extra["eyebrow"], 24, False, (214, 231, 227), margin_top=10), 112, 1.0)
            c.paint(Block(v["headline"], 76, True, white, line_height=1.18, margin_top=66), 150, 1.0)
            for i, key in enumerate(("step_1", "step_2", "step_3")):
                c.paint(Block(f"{i + 1}  {extra[key]}", 29, True, white, line_height=1.3, pill=(*secondary, 230), pad=(18, 24)), 430 + i * 145, .86)
            c.paint(Block(v["cta"], 30, True, primary, pill=white, pad=(17, 30), align="center"), 900, .9)
            c.paint(Block(extra["footer"], 21, False, (214, 231, 227)), 985, 1.0)
        elif req.template_key == "quote_square":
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

        _paste_logo(img, req.logo, req.logo_position, min(w, h) / 1080)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return DesignResult(png=buf.getvalue(), width=w, height=h)

    def render_platform(self, req: DesignRequest) -> DesignResult:
        """Responsive social composition: layout changes with the target canvas, not only crop."""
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
        img = _gradient(w, h, primary, dark, diagonal=not vertical)
        c = _Canvas(img, req.rtl, margin, w - margin)
        image_box = None
        if req.image_path:
            if vertical:
                image_box = (margin, int(h * .08), w - margin, int(h * .34))
            elif wide:
                image_box = (margin, margin, int(w * .35), h - margin)
            else:
                image_box = (margin, margin, margin + int(min(w, h) * .28), margin + int(min(w, h) * .28))
            _paste_media(img, req.image_path, image_box, max(18, int(24 * scale)), req.image_focus)

        title_size = max(42, int((82 if vertical else 76 if wide else 92) * scale))
        body_size = max(24, int((34 if vertical else 30) * scale))
        small = max(18, int(24 * scale))
        if req.template_key == "steps_square":
            bg = Image.new("RGB", (w, h), primary)
            img = bg
            c = _Canvas(img, req.rtl, margin, w - margin)
            if image_box:
                _paste_media(img, req.image_path, image_box, max(18, int(20 * scale)), req.image_focus)
            c.paint(Block(brand, small + 8, True, white), margin, 1.0)
            c.paint(Block(extra["eyebrow"], small, False, (214, 231, 227), margin_top=8), margin + small + 12, 1.0)
            top = int(h * (.22 if vertical else .20))
            c.paint(Block(v["headline"], title_size, True, white, line_height=1.18), top, 1.0)
            step_top = int(h * (.46 if vertical else .50))
            gap = max(10, int(h * (.025 if vertical else .035)))
            for i, key in enumerate(("step_1", "step_2", "step_3")):
                c.paint(Block(f"{i + 1}  {extra[key]}", body_size, True, white, line_height=1.25,
                              pill=(*secondary, 230), pad=(max(14, int(18 * scale)), max(18, int(24 * scale)))),
                        step_top + i * (int(h * (.105 if vertical else .14)) + gap), .9)
        elif req.template_key == "problem_solution_square":
            img = Image.new("RGB", (w, h), (245, 247, 245))
            c = _Canvas(img, req.rtl, margin, w - margin)
            if image_box:
                _paste_media(img, req.image_path, image_box, max(18, int(22 * scale)), req.image_focus)
            c.paint(Block(brand, small + 6, True, primary), margin, 1.0)
            c.paint(Block(extra["eyebrow"], small, False, _rgb("#62706C", "#62706C"), margin_top=8), margin + small + 12, 1.0)
            top = int(h * (.22 if vertical else .24))
            c.paint(Block(v["headline"], title_size, True, ink, line_height=1.18), top, 1.0)
            c.paint(Block(v["description"], body_size, False, _rgb("#65726E", "#65726E"), line_height=1.4, margin_top=18), top + int(h * .16), 1.0)
            box_y = int(h * (.55 if vertical else .58)); box_gap = max(12, int(w * .018))
            c.paint(Block("قبل\n" + extra["before"], body_size, True, _rgb("#4E5D58", "#4E5D58"), line_height=1.3, pill=_rgb("#E7EBE9", "#E7EBE9"), pad=(18, 20)), box_y, .82)
            c.paint(Block("بعد\n" + extra["after"], body_size, True, white, line_height=1.3, pill=primary, pad=(18, 20)), box_y + int(h * .15), .82)
        else:
            groups = [[Block(brand, max(26, int(40 * scale)), alpha=.85)],
                      [Block(v["headline"], title_size, True, white, line_height=1.2),
                       Block(v["description"], body_size, alpha=.9, line_height=1.4, margin_top=18)]]
            if v["price"]:
                groups.append([Block(v["price"], max(42, int(76 * scale)), True, ink, pill=secondary, pad=(10, 34), radius=20)])
            groups.append([Block(v["cta"], body_size + 4, True, primary, pill=white, pad=(16, 34))])
            _space_between(c, groups, int(h * (.42 if vertical else .16)), h - margin)

        _paste_logo(img, req.logo, req.logo_position, scale)
        buf = io.BytesIO(); img.save(buf, "PNG", optimize=True)
        return DesignResult(png=buf.getvalue(), width=w, height=h)


def diagnostics() -> dict:
    return {
        "python": sys.executable,
        "raqm": HAS_RAQM,
        "font_regular": _font_path(False),
        "font_bold": _font_path(True),
    }
