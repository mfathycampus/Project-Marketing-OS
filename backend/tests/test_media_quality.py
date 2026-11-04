"""Media quality: varied light looks, readable product screenshots, product in every video scene, reel covers."""
import subprocess
import uuid

import pytest
from PIL import Image, ImageDraw

from app.designs.pro_templates import LOOKS, _theme, build_html, contrast, layout_for
from app.designs.provider import DesignRequest
from app.designs.service import choose_look, fill_scene_media, video_look
from app.media.focus import clip_plan, crop_box, zoom_crop
from app.models import ContentItem
from tests.test_api import REQ, campaign_payload, make_project


def _shot(path, busy_at=(0.75, 0.3)):
    im = Image.new("RGB", (1920, 1080), "#f4f6f8")
    d = ImageDraw.Draw(im)
    x, y = int(busy_at[0] * 1920), int(busy_at[1] * 1080)
    for i in range(40):  # lots of detail in one area
        d.line((x - 300, y - 200 + i * 10, x + 300, y - 200 + i * 10), fill="#333", width=2)
    im.save(path)
    return path


# ---------- looks ----------

@pytest.mark.parametrize("look", LOOKS)
def test_every_look_is_light_and_readable(look):
    for primary, secondary in (("#0F766E", "#f2b84b"), ("#FACC15", "#7DD3FC"), ("#1D4ED8", "#F59E0B")):
        t = _theme("offer_square", primary, secondary, look)
        assert t["dark"] is False and t["glow1"] == "transparent"
        assert contrast(t["fg"], t["bg"]) >= 7
        assert contrast(t["accent-text"], t["bg"]) >= 4.5
        assert contrast(t["cta-fg"], t["cta-bg"]) >= 4.5
        assert contrast(t["price-fg"], t["price-bg"]) >= 4.5


def test_look_is_drawn():
    html = build_html(DesignRequest("offer_square", {"headline": "h", "cta": "c"}, look="sun"), 1080, 1350)
    assert "look-sun" in html and 'class="deco d1"' in html
    assert 'look-' not in build_html(DesignRequest("offer_square", {"headline": "h", "cta": "c"}), 1080, 1350).split('<body')[1].split('>')[0]


def test_neighbouring_posts_get_different_looks(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=6))
    camp = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 6}).json()
    picked = []
    for it in camp["items"]:
        item = session.get(ContentItem, uuid.UUID(it["id"]))
        look = choose_look(session, item)
        item.design = {**item.design, "look": look}
        session.commit()
        picked.append(look)
    assert all(a != b for a, b in zip(picked, picked[1:]))
    assert len(set(picked[:5])) == 5  # five posts, five looks


def test_video_look_follows_the_design_look():
    assert video_look("auto", "cream") == "cream" and video_look("auto", "frame") == "clean"
    assert video_look("calm", "cream") == "calm"  # an explicit brand choice wins
    assert video_look("auto", "") == "clean"


# ---------- screenshots ----------

def test_wide_screenshot_is_cut_to_its_busy_part(tmp_path):
    with Image.open(_shot(tmp_path / "s.png")) as im:
        part = zoom_crop(im, None)
    assert part.width < 1000 and abs(part.width / part.height - 1.6) < 0.02
    box = crop_box((1920, 1080), (0.75, 0.3), 2.2, 1.6)
    assert box[0] > 900  # moved to the right, where the detail is
    small = Image.new("RGB", (800, 500))
    assert zoom_crop(small, None) is small  # small images are left alone


def test_wide_media_goes_under_the_text_in_a_square():
    assert layout_for(1080, 1080, True, 1.6) == "stack" and layout_for(1080, 1080, True, 0.5) == "square"


# ---------- video ----------

def test_every_scene_gets_a_recording():
    lib = [{"id": "a", "kind": "video", "description": "يسجل عنك خطوة خطوة"},
           {"id": "b", "kind": "video", "description": "دليلك المصور والمرقم"},
           {"id": "c", "kind": "image", "description": "لوجو معين", "width": 500, "height": 500},
           {"id": "d", "kind": "video", "description": "تعديل الدليل بسهولة"}]
    scenes = ["كم ساعة تكتب؟", "دليلك المصور جاهز", "تقدر تعدل الدليل بسهولة", "جرّب الآن"]
    out = fill_scene_media(scenes, ["", "", "", ""], lib, "جرّب الآن", ["", "", "", ""], ["", "", "", ""])
    assert out[3] == "" and "c" not in out and len({x for x in out if x}) == 3
    assert out[1] == "b" and out[2] == "d"  # matched by the words of the scene
    kept = fill_scene_media(scenes, ["d", "", "", ""], lib, "جرّب الآن", ["", "5|ساعات", "", ""], [])
    assert kept[0] == "d" and kept[1] == ""  # the AI's pick stays; a stat scene keeps its number


def test_recording_plays_where_things_happen(tmp_path):
    from app.video.renderer import ffmpeg_exe

    base = Image.new("RGB", (640, 360), "#f4f6f8")
    raw = b""
    for f in range(10 * 10):  # 10 s at 10 fps: still for 6 s, then a box moving in the bottom-right
        im = base.copy()
        if f >= 60:
            ImageDraw.Draw(im).rectangle((480 + (f % 10) * 8, 260, 520 + (f % 10) * 8, 300), fill="black")
        raw += im.tobytes()
    path = tmp_path / "rec.mp4"
    subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x360", "-r", "10",
                    "-i", "-", "-pix_fmt", "yuv420p", str(path)], input=raw, check=True)
    start, (fx, fy) = clip_plan(str(path), 3.0, ffmpeg_exe())
    assert start >= 5.0 and fx > 0.7 and fy > 0.65


def test_reel_cover_keeps_text_in_the_grid_crop():
    html = build_html(DesignRequest("offer_square", {"headline": "h", "cta": "c"}, platform="reel_cover", look="paper"),
                      1080, 1920)
    assert "--safe-top:269px" in html and "--safe-bottom:269px" in html


def test_instagram_posts_the_4_5_layout(client, fake_llm, session, monkeypatch):
    from app.publishing import service as pub

    assert pub.FEED_ASSET["instagram"] == "instagram_feed" and pub.FEED_ASSET["facebook"] == "instagram_feed"


# ---------- variety ----------

def test_recent_posts_reach_the_prompt(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=2))
    client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    fake_llm.responses.append(campaign_payload(n=2))
    client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    second = fake_llm.calls[-1].user_message
    assert "<recent_posts>" in second and "عرض نهاية الأسبوع" in second and "offer_square×2" in second


def test_sound_effects_track():
    import io
    import wave

    from app.video import sfx

    ev = sfx.events_for([0.0, 3.0, 6.0], cta_index=2)
    assert ("whoosh" in {n for _, n in ev}) and (6.18, "chime") in [(round(a, 2), n) for a, n in ev]
    data = sfx.track(ev, 8.0)
    with wave.open(io.BytesIO(data)) as w:
        assert w.getnchannels() == 2 and abs(w.getnframes() / w.getframerate() - 8.0) < 0.01


def test_camera_follows_the_action():
    from app.media.focus import at

    pts = [(0.0, 0.2, 0.5), (0.5, 0.6, 0.5), (1.0, 0.8, 0.5)]
    assert at(pts, 0.0) == (0.2, 0.5) and 0.2 < at(pts, 0.25)[0] < 0.6 and at(pts, 5.0) == (0.8, 0.5)


# ---------- the finished video file ----------

def _mp4(seconds, size="1080x1920", audio="sine=frequency=440", fps=30):
    from app.video.renderer import ffmpeg_exe

    cmd = [ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", f"color=c=white:s={size}:d={seconds}:r={fps}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"{audio}:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-shortest", "-f", "mp4",
            "-movflags", "frag_keyframe+empty_moov", "-"]
    return subprocess.run(cmd, capture_output=True, check=True).stdout


def test_a_good_reel_passes():
    from app.video.checks import check

    r = check(_mp4(5))
    assert r["issues"] == [] and r["info"]["width"] == 1080 and r["info"]["has_audio"] and 4.5 < r["info"]["seconds"] < 5.5


def test_bad_videos_are_caught():
    from app.video.checks import check

    codes = lambda **kw: {i["code"]: i["severity"] for i in check(**kw)["issues"]}  # noqa: E731
    assert codes(mp4=_mp4(2)) == {"video_too_short": "error"}
    assert codes(mp4=_mp4(4, size="640x360")) == {"video_low_res": "error", "video_not_vertical": "warning"}
    assert codes(mp4=_mp4(4, audio=None)) == {"video_no_audio": "warning"}
    assert codes(mp4=_mp4(4, audio="anullsrc=r=44100:cl=stereo")) == {"video_silent": "warning"}  # "-inf dB"
    good = _mp4(4)
    assert "video_voice_missing" in codes(mp4=good, expect_voice=True, voiced=[False, True, True, False], closing=3)
    assert "video_voice_missing" not in codes(mp4=good, expect_voice=True, voiced=[True, True, False], closing=2)
    assert "video_voice_missing" in codes(mp4=good, expect_voice=True, voiced=[True, True, False], closing=None)
    assert codes(mp4=_mp4(4, size="1080x1080"), aspect="1:1") == {}  # LinkedIn's square video is right
    truncated = good[: len(good) // 2]  # a damaged file: readable header, broken frames
    assert codes(mp4=truncated) == {"video_unreadable": "error"} or "video_unreadable" in codes(mp4=truncated)
    assert codes(mp4=b"not a video") == {"video_unreadable": "error"}


def test_video_problems_reach_the_card_and_block_approval(client, fake_llm, session, tmp_path, monkeypatch):
    from app.designs.service import DesignService
    from app.storage.local import LocalStorage
    from app.video import renderer
    from tests.test_designs import StubProvider

    pid = make_project(client)
    data = campaign_payload(n=1)
    data["content_items"][0]["media_type"] = "video"
    data["content_items"][0]["design"] = {**data["content_items"][0]["design"], "video_scenes": ["أ", "ب"]}
    fake_llm.responses.append(data)
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1, "video_count": 1}).json()["items"][0]["id"]
    short = _mp4(2)
    monkeypatch.setattr(renderer.VideoRenderer, "render", lambda self, req, on_progress=None: renderer.VideoResult(
        mp4=short, width=1080, height=1920, duration_ms=2000))
    DesignService(session, StubProvider(), LocalStorage(str(tmp_path))).generate(uuid.UUID(iid))
    item = session.get(ContentItem, uuid.UUID(iid))
    session.refresh(item)
    qa = item.design["qa"]
    issue = next(i for i in qa["issues"] if i["code"] == "video_too_short")
    assert issue["platforms"] == ["video"] and "الفيديو" in issue["message"] and qa["ok"] is False
    from app.content.quality import blocking
    assert blocking(item)

# ---------- post editor ----------

def test_editor_changes_look_template_and_design_words(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    r = client.patch(f"/api/v1/content-items/{iid}", json={"look": "sun", "template_key": "steps_square",
                                                           "fields": {"step_1": "سجّل", "step_2": "اكتب", "step_3": "انشر", "evil": "x"}})
    d = r.json()["design"]
    assert d["look"] == "sun" and d["look_chosen"] and d["template_key"] == "steps_square"
    assert d["fields"]["step_3"] == "انشر" and "evil" not in d["fields"]


def test_preview_draws_unsaved_edits_without_saving(client, fake_llm, session, monkeypatch):
    from app.api import design_routes
    from app.designs.provider import DesignResult

    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    seen = {}

    class Fake:
        name = "html"

        def render_platform(self, req):
            seen.update(look=req.look, size=req.output_size, headline=req.values["headline"])
            return DesignResult(png=b"\x89PNG fake", width=1, height=1)

        render = render_platform

    client.app.dependency_overrides[design_routes.get_designer] = lambda: Fake()
    try:
        r = client.post(f"/api/v1/content-items/{iid}/preview", json={"look": "cream", "headline": "عنوان جديد", "platform": "instagram_story"})
        bad = client.post(f"/api/v1/content-items/{iid}/preview", json={"template_key": "problem_solution_square", "fields": {"before": ""}})
    finally:
        client.app.dependency_overrides.pop(design_routes.get_designer, None)
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    assert seen == {"look": "cream", "size": (1080, 1920), "headline": "عنوان جديد"}
    assert bad.status_code == 422
    item = session.get(ContentItem, uuid.UUID(iid))
    session.refresh(item)
    assert item.headline != "عنوان جديد" and item.design.get("look") != "cream"  # nothing saved


def test_a_check_that_cannot_run_does_not_pass_the_video(monkeypatch):
    from app.designs.provider import DesignRequest
    from app.designs.service import DesignService
    from app.video import checks
    from app.video.renderer import VideoRequest

    monkeypatch.setattr(checks, "probe", lambda mp4: (_ for _ in ()).throw(RuntimeError("ffmpeg missing")))
    out = DesignService._check_video(b"x", VideoRequest(scenes=["أ"]), DesignRequest("offer_square", {}))
    assert out["issues"][0] == {"code": "video_unreadable", "severity": "error"}


def test_video_file_report_does_not_count_as_a_measured_layout(client, fake_llm, session):
    from app.content.quality import check_item

    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    item = session.get(ContentItem, uuid.UUID(iid))
    rep = check_item(session, item, {"base": None, "video": {"issues": []}})
    assert rep["visual_checked"] is False
