"""The device mockups (app/video/mockups.py) play screen recordings through the renderer's clip reader, which they
import at call time because the renderer imports them. These paths had no test: a phone and a browser window, each
showing a recording, must show the recording's moving frames, and the modules must import in any order."""
import subprocess
import sys

import pytest

from app.video import mockups, renderer, textfx


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(renderer, "FPS", 4)


def _recording(tmp_path, w, h):
    out = tmp_path / f"rec-{w}x{h}.mp4"
    subprocess.run([renderer.ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", f"testsrc2=size={w}x{h}:rate=10:duration=2", "-pix_fmt", "yuv420p", str(out)], check=True)
    return str(out)


@pytest.mark.parametrize("kind,size", [("phone", (360, 780)), ("browser", (1280, 720))])
def test_a_recording_plays_inside_the_mockup(tmp_path, kind, size):
    path = _recording(tmp_path, *size)
    w, h, margin = 1080, 1920, 80
    if kind == "phone":
        device = mockups._Phone(path, mockups._phone_layout(w, h, margin, True), 2.0)
    else:
        device = mockups._Browser(path, mockups._browser_layout(w, h, margin, size[0] / size[1]), 2.0)
    try:
        assert device.reader is not None  # the renderer's clip reader, not a still frame
        first, _ = device.render(0.0, enters=False)
        later = first
        for i in range(1, 5):  # a few frames later the screen content has moved on
            later, _ = device.render(i / renderer.FPS, enters=False)
        assert first.size == later.size and first.tobytes() != later.tobytes()
    finally:
        device.close()


def test_a_video_with_a_browser_recording_renders(tmp_path):
    res = renderer.VideoRenderer().render(renderer.VideoRequest(["شاشة الكمبيوتر"], media=[_recording(tmp_path, 1280, 720)],
                                                                music="none", sfx=False))
    assert res.mp4 and res.duration_ms > 0


def test_split_modules_import_in_any_order_and_renderer_still_exports_them():
    for first in ("app.video.mockups", "app.video.textfx", "app.video.renderer"):
        subprocess.run([sys.executable, "-c", f"import {first}; import app.video.renderer"], check=True)
    assert renderer._Phone is mockups._Phone and renderer._Browser is mockups._Browser
    assert renderer.parse_stat is textfx.parse_stat and renderer.reveal_lines is textfx.reveal_lines
