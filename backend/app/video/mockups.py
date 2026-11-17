"""Device mockups for app media in videos: a phone (screenshots scroll or zoom, recordings play) and a
browser window (wide screenshots/recordings), with a pointer or finger tapping the focus point."""
import io
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from app.media.focus import auto_focus as _auto_focus
from app.video.textfx import _ease_back, _smooth


def ffmpeg_exe() -> str:
    """The renderer's FFmpeg lookup, fetched at call time (the renderer imports this module)."""
    from app.video.renderer import ffmpeg_exe as find

    return find()


def _phone_layout(w: int, h: int, margin: int, rtl: bool) -> dict:
    """Where the phone mockup and the text go when a scene shows app media.
    Tall frames: text on top, phone below. Square/wide frames: phone on one side, text on the other."""
    if h >= w * 1.5:  # 9:16
        pw = int(w * 0.56)
        ph = int(pw * 2.05)
        px, py = (w - pw) // 2, h - ph - 110
        text = (w // 2, (margin + 40 + py) // 2, w - 2 * margin, py - margin - 60)
    elif h > w:  # 4:5
        pw = int(w * 0.40)
        ph = int(pw * 2.05)
        px, py = (w - pw) // 2, h - ph - 60
        text = (w // 2, (margin + py) // 2 + 10, w - 2 * margin, py - margin - 30)
    else:  # 1:1 and 16:9: side by side (RTL reads right to left, so the text sits on the right)
        ph = int(h * 0.84)
        pw = int(ph / 2.05)
        py = (h - ph) // 2 + 10
        px = int(w * 0.09) if rtl else w - int(w * 0.09) - pw
        x0, x1 = (px + pw + 70, w - margin) if rtl else (margin, px - 70)
        text = ((x0 + x1) // 2, h // 2, x1 - x0, h - 2 * margin)
    return {"phone": (px, py, pw, ph), "text": text}


class _Phone:
    """App screenshot or screen recording inside a phone mockup. Screenshots taller than the screen scroll
    slowly (like someone browsing the app); others zoom in gently. Recordings play inside the screen."""

    def __init__(self, path: str, geo: dict, seconds: float, focus=None):
        self.focus = tuple(focus) if focus else None
        self.px, self.py, self.pw, self.ph = geo["phone"]
        bezel = max(10, self.pw // 34)
        self.sw, self.sh = self.pw - 2 * bezel, self.ph - 2 * bezel
        self.bezel, self.seconds = bezel, seconds
        r_out, r_in = int(self.pw * 0.14), int(self.pw * 0.12)
        pad = 60  # room for the shadow
        self.pad = pad
        body = Image.new("RGBA", (self.pw + 2 * pad, self.ph + 2 * pad), (0, 0, 0, 0))
        sh = Image.new("L", body.size, 0)
        ImageDraw.Draw(sh).rounded_rectangle((pad + 10, pad + 30, pad + self.pw - 10, pad + self.ph + 10), r_out, fill=150)
        body.putalpha(sh.filter(ImageFilter.GaussianBlur(28)))
        d = ImageDraw.Draw(body)
        d.rounded_rectangle((pad, pad, pad + self.pw, pad + self.ph), r_out, fill=(18, 20, 24, 255),
                            outline=(70, 74, 82, 255), width=3)
        self.body = body
        self.mask = Image.new("L", (self.sw, self.sh), 0)
        ImageDraw.Draw(self.mask).rounded_rectangle((0, 0, self.sw - 1, self.sh - 1), r_in, fill=255)
        iw = int(self.sw * 0.30)  # dynamic-island pill
        self.island = (pad + bezel + (self.sw - iw) // 2, pad + bezel + int(self.sh * 0.018), iw, int(self.sw * 0.075))
        self.reader, self.still = None, None
        if Path(path).suffix.lower() in (".mp4", ".mov", ".m4v", ".webm", ".mkv"):
            from app.media.focus import clip_plan

            start, moving = clip_plan(path, seconds, ffmpeg_exe())
            from app.video.renderer import _ClipReader  # renderer imports this module, so resolve at call time
            self.reader = _ClipReader(Path(path), self.sw, self.sh, seconds, start, moving)
        else:
            with Image.open(path) as im:
                im = im.convert("RGB")
                k = self.sw / im.width
                if im.height * k < self.sh:  # short/wide image: cover the screen
                    k = self.sh / im.height
                self.still = im.resize((max(self.sw, int(im.width * k)), max(self.sh, int(im.height * k))), Image.LANCZOS)

    def _screen(self, t: float) -> Image.Image:
        self.tap = None
        if self.reader is not None:
            shot = self.reader.next()
            return shot if shot is not None else Image.new("RGB", (self.sw, self.sh), (0, 0, 0))
        if self.focus:
            return self._focused(t)
        im, p = self.still, max(0.0, min(1.0, (t - 0.4) / max(0.1, self.seconds - 0.8)))
        p = p * p * (3 - 2 * p)  # smoothstep
        x0 = (im.width - self.sw) // 2
        if im.height - self.sh > self.sh * 0.15:  # tall screenshot: scroll down through it
            y0 = int((im.height - self.sh) * p * 0.85)
            return im.crop((x0, y0, x0 + self.sw, y0 + self.sh))
        z = 1 + 0.08 * p  # otherwise a slow push-in
        cw, ch = int(self.sw / z), int(self.sh / z)
        cx, cy = im.width // 2, im.height // 2
        return im.crop((cx - cw // 2, cy - ch // 2, cx - cw // 2 + cw, cy - ch // 2 + ch)).resize((self.sw, self.sh), Image.BILINEAR)

    def _focused(self, t: float) -> Image.Image:
        """Scroll so the focus point comes into view, tap it, then push in around it."""
        im = self.still
        fx, fy = self.focus
        y_target = max(0, min(im.height - self.sh, int(fy * im.height - self.sh / 2)))
        y0 = int(y_target * _smooth((t - 0.3) / 0.8))
        crop = im.crop(((im.width - self.sw) // 2, y0, (im.width - self.sw) // 2 + self.sw, y0 + self.sh))
        tx, ty = fx * im.width - (im.width - self.sw) / 2, fy * im.height - y0
        z = 1 + 0.14 * _smooth((t - TAP_AT - 0.4) / max(0.5, self.seconds - TAP_AT - 0.8))
        if z > 1.001:  # zoom around the tapped point
            cw, ch = self.sw / z, self.sh / z
            x0 = min(max(tx - cw / 2, 0), self.sw - cw)
            yy = min(max(ty - ch / 2, 0), self.sh - ch)
            crop = crop.crop((int(x0), int(yy), int(x0 + cw), int(yy + ch))).resize((self.sw, self.sh), Image.BILINEAR)
            tx, ty = (tx - x0) * z, (ty - yy) * z
        self.tap = (tx, ty)
        return crop

    def render(self, t: float, enters: bool):
        img = self.body.copy()
        img.paste(self._screen(t), (self.pad + self.bezel, self.pad + self.bezel), self.mask)
        x, y, iw, ih = self.island
        ImageDraw.Draw(img).rounded_rectangle((x, y, x + iw, y + ih), ih // 2, fill=(8, 8, 10, 255))
        if self.tap and t >= TAP_AT - 0.35:  # finger tap: a dot presses, then a ring spreads out
            _tap_marks(img, self.pad + self.bezel + self.tap[0], self.pad + self.bezel + self.tap[1], t - TAP_AT,
                       int(self.sw * 0.075))
        dy = int(math.sin(t * 2 * math.pi / 3.2) * 8)  # gentle float
        if enters:
            dy += int((1 - _ease_back(t / 0.7)) * self.ph * 0.6)
        return img, (self.px - self.pad, self.py - self.pad + dy)

    def close(self) -> None:
        if self.reader is not None:
            self.reader.close()


TAP_AT = 1.35  # seconds into a scene when the pointer clicks / the finger taps the focus point
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv")


def _tap_marks(img: Image.Image, x: float, y: float, dt: float, r: int) -> None:
    """Touch/click feedback at (x, y): a soft dot that presses down, then an expanding ring."""
    d = ImageDraw.Draw(img, "RGBA")
    if -0.35 <= dt <= 0.35:
        k = 1 - 0.25 * _smooth((dt + 0.35) / 0.35) if dt < 0 else 0.75 + 0.25 * _smooth(dt / 0.35)
        rr = r * k
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 255, 255, 150), outline=(20, 20, 24, 90), width=3)
    if 0 <= dt <= 0.7:
        p = dt / 0.7
        rr = r * (1 + 2.2 * p)
        d.ellipse((x - rr, y - rr, x + rr, y + rr), outline=(255, 255, 255, int(230 * (1 - p))), width=max(3, r // 6))


def _media_size(path: str) -> tuple[int, int] | None:
    """Displayed size of an image or video (rotation applied), None if unreadable."""
    try:
        if Path(path).suffix.lower() in VIDEO_EXT:
            png = subprocess.run([ffmpeg_exe(), "-v", "error", "-i", path, "-frames:v", "1", "-f", "image2pipe",
                                  "-c:v", "png", "-"], capture_output=True, timeout=60).stdout
            with Image.open(io.BytesIO(png)) as im:
                return im.size
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return None


def _browser_layout(w: int, h: int, margin: int, ar: float) -> dict:
    """Desktop window for wide screenshots/recordings: text above, the window large below. In tall frames the window
    is nearly square and almost full width, showing a readable part of the screen (the camera moves inside it)."""
    ar = max(1.2, min(2.2, ar))
    bar = int(min(w, h) * 0.05)
    if h > w:
        ar = 1.08 if h >= w * 1.5 else 1.45  # 9:16 / 4:5
        bw = w - 60
        bh = int(bw / ar) + bar
        py = (h - bh) // 2 + int(h * 0.1)
        text = (w // 2, (margin + 30 + py) // 2, w - 2 * margin, py - margin - 70)
    else:
        band = int(h * 0.24)
        avail = h - band - margin - 30
        bw = min(w - 2 * margin, int((avail - bar) * ar))
        bh = int(bw / ar) + bar
        py = band + 10 + (avail - bh) // 2
        text = (w // 2, (margin + band) // 2 + 10, w - 2 * margin, band - margin // 2)
    return {"phone": ((w - bw) // 2, py, bw, bh), "bar": bar, "text": text}


class _Browser:
    """Wide screenshot / recording inside a desktop browser window. With a focus point, a mouse pointer glides to
    it, clicks, and the camera zooms into that part of the screen; without one, a slow push-in."""

    def __init__(self, path: str, geo: dict, seconds: float, focus=None):
        self.px, self.py, self.bw, self.bh = geo["phone"]
        self.bar, self.seconds = geo["bar"], seconds
        self.focus = tuple(focus) if focus else None
        self.sw, self.sh = self.bw, self.bh - self.bar
        pad, r = 50, 18
        self.pad = pad
        body = Image.new("RGBA", (self.bw + 2 * pad, self.bh + 2 * pad), (0, 0, 0, 0))
        sh = Image.new("L", body.size, 0)
        ImageDraw.Draw(sh).rounded_rectangle((pad + 6, pad + 22, pad + self.bw - 6, pad + self.bh + 8), r, fill=140)
        body.putalpha(sh.filter(ImageFilter.GaussianBlur(24)))
        d = ImageDraw.Draw(body)
        d.rounded_rectangle((pad, pad, pad + self.bw, pad + self.bh), r, fill=(235, 238, 242, 255))
        cy, dot = pad + self.bar / 2, self.bar * 0.13
        for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            cx = pad + self.bar * 0.55 + i * self.bar * 0.42
            d.ellipse((cx - dot, cy - dot, cx + dot, cy + dot), fill=c)
        d.rounded_rectangle((pad + self.bw * 0.22, cy - self.bar * 0.26, pad + self.bw * 0.78, cy + self.bar * 0.26),
                            int(self.bar * 0.26), fill=(255, 255, 255, 255))
        self.body = body
        self.mask = Image.new("L", (self.sw, self.sh), 0)
        md = ImageDraw.Draw(self.mask)
        md.rounded_rectangle((0, 0, self.sw - 1, self.sh - 1), r, fill=255)
        md.rectangle((0, 0, self.sw, r), fill=255)  # square top corners under the title bar
        self.cursor = None
        self.explicit = self.focus is not None  # user-set point: pointer, click and highlight; auto point: zoom only
        self.reader, self.still = None, None
        if Path(path).suffix.lower() in VIDEO_EXT:
            # play the stretch where something happens, framed on where it happens (not an idle centre)
            from app.media.focus import clip_plan

            from app.media.focus import camera_path

            start, moving = clip_plan(path, seconds, ffmpeg_exe())
            from app.video.renderer import _ClipReader  # renderer imports this module, so resolve at call time
            cam = camera_path(path, start, seconds, self.focus or moving, ffmpeg_exe()) if not self.focus else None
            self.reader = _ClipReader(Path(path), self.sw, self.sh, seconds, start, self.focus or moving, cam)
        else:
            from app.video.themes import cursor

            with Image.open(path) as im:
                self.still = im.convert("RGB")  # full screenshot; the view (crop) moves over it
            if self.focus is None:
                self.focus = _auto_focus(self.still)
            if self.explicit:
                self.cursor = cursor(max(26, self.sw // 22))

    def _screen(self, t: float):
        if self.reader is not None:
            shot = self.reader.next()
            return (shot if shot is not None else Image.new("RGB", (self.sw, self.sh), (0, 0, 0))), None
        W, H = self.still.size
        fx, fy = self.focus
        # base view = the largest window-shaped area of the screenshot, slid towards the focus point
        scr_ar = self.sw / self.sh
        bw, bh = (H * scr_ar, H) if W / H > scr_ar else (W, W / scr_ar)
        start = TAP_AT + 0.15 if self.explicit else 0.5
        p = _smooth((t - start) / max(0.6, self.seconds - start - 0.4))
        z = 1 + (0.75 if self.explicit else 0.55) * p  # then push in on the important part
        cw, ch = bw / z, bh / z
        cx = W / 2 + (fx * W - W / 2) * (0.6 + 0.4 * p)
        cy = H / 2 + (fy * H - H / 2) * (0.6 + 0.4 * p)
        x0, y0 = min(max(cx - cw / 2, 0), W - cw), min(max(cy - ch / 2, 0), H - ch)
        frame = self.still.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch))).resize((self.sw, self.sh), Image.LANCZOS)
        target = ((fx * W - x0) / cw * self.sw, (fy * H - y0) / ch * self.sh)
        return frame, target

    def render(self, t: float, enters: bool):
        img = self.body.copy()
        screen, target = self._screen(t)
        ox, oy = self.pad, self.pad + self.bar
        img.paste(screen, (ox, oy), self.mask)
        if self.explicit and target is not None and t > TAP_AT + 0.5:  # highlight box around the clicked spot
            a = min(1.0, (t - TAP_AT - 0.5) / 0.3)
            pulse = 1 + 0.04 * math.sin((t - TAP_AT) * 2 * math.pi / 1.1)
            bw2, bh2 = self.sw * 0.30 * pulse, self.sh * 0.12 * pulse
            x, y = ox + target[0], oy + target[1]
            hl = getattr(self, "highlight", (245, 158, 11))
            ImageDraw.Draw(img, "RGBA").rounded_rectangle((x - bw2 / 2, y - bh2 / 2, x + bw2 / 2, y + bh2 / 2),
                                                          int(bh2 * 0.3), outline=(*hl, int(255 * a)), width=7)
        if self.cursor is not None and target is not None:
            start = (self.sw * 0.92, self.sh * 1.08)
            k = _smooth((t - 0.25) / (TAP_AT - 0.35))
            x = start[0] + (target[0] - start[0]) * k
            y = start[1] + (target[1] - start[1]) * k
            if t >= TAP_AT - 0.05:
                _tap_marks(img, ox + x, oy + y, t - TAP_AT, int(self.sw * 0.035))
            cur = self.cursor
            if abs(t - TAP_AT) < 0.12:  # pressed
                cur = cur.resize((int(cur.width * 0.88), int(cur.height * 0.88)), Image.BILINEAR)
            img.alpha_composite(cur, (int(min(max(ox + x, 0), img.width - cur.width)),
                                      int(min(max(oy + y, 0), img.height - cur.height))))
        dy = int(math.sin(t * 2 * math.pi / 3.6) * 5)
        if enters:
            dy += int((1 - _ease_back(t / 0.7)) * self.bh * 0.7)
        return img, (self.px - self.pad, self.py - self.pad + dy)

    def close(self) -> None:
        if self.reader is not None:
            self.reader.close()
