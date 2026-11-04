"""The finished video file, checked before it goes for approval: what the platforms will refuse or show badly.

Read from the file itself (ffmpeg), not from what we asked the renderer for: length, size, shape, frame rate,
whether there is sound at all and whether it is heard, and how big the file is.
"""
import re
import subprocess
import tempfile
from pathlib import Path

# Reels / TikTok / Facebook video: shortest the platforms accept, the length that still performs, the size the
# upload handles comfortably
MIN_SECONDS, MAX_GOOD_SECONDS, HARD_MAX_SECONDS = 3.0, 90.0, 900.0
MIN_SHORT_SIDE, MAX_MB = 720, 100
SILENT_DB = -50.0  # max volume below this: nothing anyone will hear


def probe(mp4: bytes) -> dict:
    """{seconds, width, height, fps, has_audio, max_db, mb} of an MP4 (missing keys = not found)."""
    from app.video.renderer import ffmpeg_exe

    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "v.mp4"
        f.write_bytes(mp4)
        try:  # decode every frame (video and sound): a damaged stream fails here, not on the platform
            r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-v", "info", "-xerror", "-i", str(f), "-map", "0:v?",
                                "-map", "0:a?", "-af", "volumedetect", "-f", "null", "-"],
                               capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError):
            return {"mb": round(len(mp4) / 1024 ** 2, 1), "decoded": False}
    log = r.stderr or ""
    out: dict = {"mb": round(len(mp4) / 1024 ** 2, 1), "decoded": r.returncode == 0,
                 "has_audio": bool(re.search(r"Stream #\d+:\d+.*Audio:", log))}
    if m := re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", log):
        out["seconds"] = round(int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]), 2)
    if m := re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", log):
        out["width"], out["height"] = int(m[1]), int(m[2])
    if m := re.search(r"(\d+(?:\.\d+)?) fps", log):
        out["fps"] = float(m[1])
    if m := re.search(r"max_volume: (-?inf|-?\d+(?:\.\d+)?) dB", log):  # digital silence is "-inf"
        out["max_db"] = float(m[1])
    return out


RATIOS = {"9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1.0, "16:9": 16 / 9}


def issues(info: dict, expect_voice: bool = False, voiced: list[bool] | None = None, closing: int | None = None,
           aspect: str = "9:16") -> list[dict]:
    """`voiced`: per scene, whether it has his voice; `closing`: index of the call-to-action card (may stay
    silent); `aspect`: the shape the video was made for (reels 9:16, LinkedIn 1:1...)."""
    """Problems as quality issues (same shape as the design checks: code, severity, value)."""
    out: list[dict] = []
    add = lambda code, severity, value=None: out.append(  # noqa: E731
        {"code": code, "severity": severity, **({"value": value} if value is not None else {})})
    if not info.get("decoded", True) or "seconds" not in info or "width" not in info:
        add("video_unreadable", "error")
        return out
    secs, w, h = info["seconds"], info["width"], info["height"]
    if secs < MIN_SECONDS:
        add("video_too_short", "error", secs)
    elif secs > HARD_MAX_SECONDS:
        add("video_too_long", "error", round(secs))
    elif secs > MAX_GOOD_SECONDS:
        add("video_long", "warning", round(secs))
    if min(w, h) < MIN_SHORT_SIDE:
        add("video_low_res", "error", f"{w}×{h}")
    want = RATIOS.get(aspect, 9 / 16)
    if abs(w / h - want) > 0.02:
        add("video_wrong_shape" if aspect != "9:16" else "video_not_vertical", "warning", f"{w}×{h}")
    if info.get("fps") and info["fps"] < 23:
        add("video_choppy", "warning", info["fps"])
    if not info.get("has_audio"):
        add("video_no_audio", "warning")
    elif info.get("max_db") is not None and info["max_db"] < SILENT_DB:
        add("video_silent", "warning")
    if info.get("mb", 0) > MAX_MB:
        add("video_big", "warning", info["mb"])
    if expect_voice and voiced:
        gaps = sum(1 for i, v in enumerate(voiced) if not v and i != closing)  # the closing card may stay silent
        if gaps:
            add("video_voice_missing", "warning", gaps)
    return out


def check(mp4: bytes, **kw) -> dict:
    info = probe(mp4)  # never raises
    return {"issues": issues(info, **kw), "info": info}
