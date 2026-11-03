"""Where the interesting part of a screenshot or screen recording is, and how to show it readably.

A full desktop screenshot (1920x1080) shrunk into a social post is unreadable: the UI text ends up 5 px tall.
`zoom_crop` cuts the area around the focus point instead, at a size where the interface can still be read.
"""
from PIL import Image, ImageFilter


def auto_focus(im: Image.Image) -> tuple[float, float]:
    """Best guess of the interesting part of a screenshot: the window-sized area with the most detail (edges),
    leaving out a thin border where toolbars and sidebars usually sit."""
    small = im.convert("L").resize((96, max(8, int(96 * im.height / im.width))), Image.BILINEAR)
    edges = small.filter(ImageFilter.FIND_EDGES)
    W, H = edges.size
    px = edges.load()
    bw, bh = max(4, W // 3), max(4, H // 3)
    best, at = -1, (0.5, 0.5)
    for y in range(int(H * 0.08), H - bh - int(H * 0.04) + 1, 2):
        for x in range(int(W * 0.05), W - bw - int(W * 0.05) + 1, 2):
            score = sum(px[i, j] for j in range(y, y + bh, 2) for i in range(x, x + bw, 2))
            if score > best:
                best, at = score, ((x + bw / 2) / W, (y + bh / 2) / H)
    return at


def crop_box(size: tuple[int, int], focus: tuple[float, float], zoom: float, aspect: float) -> tuple[int, int, int, int]:
    """A box `1/zoom` of the width (and `aspect` wide/high) centred on `focus`, kept inside the image."""
    W, H = size
    cw = min(W, W / max(zoom, 1.0))
    ch = min(H, cw / aspect)
    cw = min(W, ch * aspect)
    cx = min(max(focus[0] * W, cw / 2), W - cw / 2)
    cy = min(max(focus[1] * H, ch / 2), H - ch / 2)
    return int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy + ch / 2)


def zoom_crop(im: Image.Image, focus: tuple[float, float] | None, zoom: float = 2.2,
              aspect: float = 1.6) -> Image.Image:
    """The readable part of a wide screenshot. Small or already-tight images are returned as they are."""
    if im.width < 1200 or im.width < im.height * 1.15:
        return im
    f = focus or auto_focus(im)
    return im.crop(crop_box(im.size, f, zoom, aspect))


_MOTION_CACHE: dict[tuple[str, float], tuple[float, list[tuple[float, float, float]], bytes | None]] = {}
_W, _H, _STEP = 96, 54, 0.5  # 2 samples a second, tiny frames: fast even for a minute-long recording


def _motion(path: str, ffmpeg: str):
    """(step, [(amount, x, y) of change between consecutive samples], a middle sample) for a recording."""
    import os
    import subprocess

    key = (path, os.path.getmtime(path) if os.path.exists(path) else 0.0)
    if key in _MOTION_CACHE:
        return _MOTION_CACHE[key]
    try:
        raw = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-vf", f"fps={1 / _STEP},scale={_W}:{_H},format=gray",
                              "-f", "rawvideo", "-"], capture_output=True, timeout=90).stdout
    except (OSError, subprocess.SubprocessError):
        raw = b""
    n = _W * _H
    frames = [raw[i:i + n] for i in range(0, len(raw) - n + 1, n)]
    diffs = []
    for a, b in zip(frames, frames[1:]):
        tot = sx = sy = 0
        for j in range(0, n, 2):
            d = abs(a[j] - b[j])
            if d > 12:
                tot += d
                sx += d * (j % _W)
                sy += d * (j // _W)
        diffs.append((tot, sx / tot / _W if tot else 0.5, sy / tot / _H if tot else 0.5))
    out = (_STEP, diffs, frames[len(frames) // 2] if frames else None)
    _MOTION_CACHE[key] = out
    return out


def clip_plan(path: str, seconds: float, ffmpeg: str = "ffmpeg") -> tuple[float, tuple[float, float]]:
    """(start second, focus point) for showing `seconds` of a screen recording: the stretch where the most happens
    on screen, framed on where it happens. A recording usually starts on an idle screen and the action is in one
    corner; playing it from 0 with a centre crop shows an empty middle."""
    step, diffs, mid = _motion(path, ffmpeg)
    if len(diffs) < 2:
        return 0.0, (0.5, 0.5)
    span = max(1, int(seconds / step))
    best_i, best = 0, -1
    for i in range(0, max(1, len(diffs) - span + 1)):
        s = sum(d[0] for d in diffs[i:i + span])
        if s > best:
            best, best_i = s, i
    win = diffs[best_i:best_i + span]
    tot = sum(d[0] for d in win)
    if tot <= 0:
        focus = auto_focus(Image.frombytes("L", (_W, _H), mid)) if mid else (0.5, 0.5)
    else:
        focus = (sum(d[0] * d[1] for d in win) / tot, sum(d[0] * d[2] for d in win) / tot)
    return round(best_i * step, 2), (min(max(focus[0], 0.0), 1.0), min(max(focus[1], 0.0), 1.0))


def camera_path(path: str, start: float, seconds: float, base: tuple[float, float],
                ffmpeg: str = "ffmpeg") -> list[tuple[float, float, float]]:
    """[(t, x, y)] where the camera looks during the scene: it follows the pointer / what changes, smoothed so it
    glides instead of jumping, and holds still when nothing moves. t is on the scene's clock."""
    step, diffs, _ = _motion(path, ffmpeg)
    pts, (x, y) = [], base
    k0 = int(start / step)
    for j in range(int(seconds / step) + 2):
        d = diffs[k0 + j] if 0 <= k0 + j < len(diffs) else (0, 0, 0)
        if d[0] > 0:
            x, y = x + (d[1] - x) * 0.45, y + (d[2] - y) * 0.45  # ease toward where it moves
        pts.append((j * step, x, y))
    return pts


def at(path_pts: list[tuple[float, float, float]], t: float) -> tuple[float, float]:
    """Camera point at scene time t (linear between samples, eased)."""
    if not path_pts:
        return 0.5, 0.5
    for (t0, x0, y0), (t1, x1, y1) in zip(path_pts, path_pts[1:]):
        if t0 <= t <= t1:
            k = (t - t0) / max(t1 - t0, 1e-6)
            k = k * k * (3 - 2 * k)
            return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k
    return path_pts[-1][1], path_pts[-1][2]
