import uuid
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image, ImageChops

from app.designs.provider import DesignRequest
from app.designs.service import DesignService
from app.video import renderer
from app.video.renderer import VideoRequest
from app.video.templates.base import TemplateFrame
from app.video.templates.registry import INFO, TEMPLATES, options, resolve, valid_key


NEW_KEYS = ("claude_creator", "illustrated_story", "product_showcase", "editorial_premium")


def test_template_registry_exposes_current_and_additions():
    assert set(INFO) == {"classic", *NEW_KEYS}
    assert [item["key"] for item in options()] == ["classic", *NEW_KEYS]
    assert valid_key("classic") and all(valid_key(key) for key in NEW_KEYS)
    assert resolve("not-a-template") is None


@pytest.mark.parametrize("key", NEW_KEYS)
@pytest.mark.parametrize("size", [(360, 640), (640, 360)])
def test_templates_draw_nonempty_responsive_background_and_safe_text_box(key, size):
    w, h = size
    template = TEMPLATES[key]
    frame = TemplateFrame(w, h, 0, 3, 0.5, 2.0, (15, 118, 110), (245, 158, 11), rtl=True)
    image = template.background(frame)
    assert image.mode == "RGBA" and image.size == size
    assert ImageChops.difference(image, Image.new("RGBA", size, image.getpixel((0, 0)))).getbbox()
    cx, cy, tw, th = template.text_box(frame, 24, None)
    assert 0 < cx < w and 0 < cy < h and 0 < tw <= w and 0 < th <= h


def test_editorial_premium_skips_quiet_rules_on_media_scenes():
    """The decorative top/bottom rules sit right where a phone/browser layout can place the headline on a
    media scene (regression: they used to cut through the text like a strikethrough)."""
    from app.video.templates.editorial_premium import TEMPLATE

    w, h = 1080, 1920
    frame = TemplateFrame(w, h, 0, 2, 0.0, 2.0, (15, 118, 110), (245, 158, 11), rtl=True)
    top_y = int(h * 0.14)
    no_media = TEMPLATE.background(frame)
    with_media = TEMPLATE.background(replace(frame, has_media=True))
    bg_pixel = no_media.getpixel((5, 5))
    assert no_media.getpixel((w // 2, top_y)) != bg_pixel  # text-only scene: the rule is drawn
    assert with_media.getpixel((w // 2, top_y)) == with_media.getpixel((5, 5))  # media scene: skipped


@pytest.mark.parametrize("key", ("classic", *NEW_KEYS))
def test_renderer_encodes_each_project_template(key, monkeypatch):
    monkeypatch.setitem(renderer.SIZES, "9:16", (360, 640))
    monkeypatch.setattr(renderer, "FPS", 2)
    result = renderer.VideoRenderer().render(VideoRequest(
        scenes=["قهوة مختصة بطابع مختلف", "اطلب الآن"], cta="اطلب الآن", brand_name="المذاق",
        style="clean", video_template=key, music="none", sfx=False,
    ))
    assert result.mp4[4:8] == b"ftyp"
    assert (result.width, result.height) == (360, 640)
    assert result.duration_ms > 0


def test_campaign_video_request_keeps_project_template(isolated_media_library):
    item = SimpleNamespace(
        id=uuid.uuid4(), design={}, cta="اطلب الآن", project_id=uuid.uuid4(), platform="instagram",
    )
    request = DesignRequest(template_key="offer_square", values={"headline": "عرض"},
                            video_template="product_showcase", video_voice="off")
    video = DesignService._video_request(item, {"headline": "عرض", "description": "", "price": ""}, request)
    assert video.video_template == "product_showcase"


def test_brand_brain_lists_and_persists_project_video_template(client):
    pid = client.post("/api/v1/projects", json={"name": "اختبار القوالب"}).json()["id"]
    saved = client.put(f"/api/v1/projects/{pid}/brand", json={"name": "اختبار", "video_template": "illustrated_story"})
    assert saved.status_code == 200, saved.text
    body = client.get(f"/api/v1/projects/{pid}/brand-brain").json()
    assert body["brand"]["video_template"] == "illustrated_story"
    assert [item["key"] for item in body["video_templates"]] == ["classic", *NEW_KEYS]
    rejected = client.put(f"/api/v1/projects/{pid}/brand", json={"name": "اختبار", "video_template": "unknown"})
    assert rejected.status_code == 422


def test_cta_ink_automatically_contrasts_with_light_and_dark_brand_accents():
    from app.video.templates.base import contrast_ink

    assert contrast_ink((245, 158, 11)) == (26, 31, 40)
    assert contrast_ink((20, 40, 60)) == (255, 255, 255)


@pytest.mark.parametrize("key", NEW_KEYS)
def test_renderer_encodes_templates_in_landscape(key, monkeypatch):
    monkeypatch.setitem(renderer.SIZES, "16:9", (640, 360))
    monkeypatch.setattr(renderer, "FPS", 2)
    result = renderer.VideoRenderer().render(VideoRequest(
        scenes=["عنوان يشرح الفائدة", "اطلب الآن"], cta="اطلب الآن", brand_name="المذاق",
        aspect="16:9", style="clean", video_template=key, music="none", sfx=False,
    ))
    assert result.mp4[4:8] == b"ftyp" and (result.width, result.height) == (640, 360)


@pytest.mark.parametrize("key", NEW_KEYS)
def test_renderer_templates_keep_device_layout_for_project_media(key, tmp_path, monkeypatch):
    monkeypatch.setitem(renderer.SIZES, "9:16", (360, 640))
    monkeypatch.setattr(renderer, "FPS", 2)
    screenshot = tmp_path / "screen.png"
    Image.new("RGB", (180, 320), (235, 240, 245)).save(screenshot)
    result = renderer.VideoRenderer().render(VideoRequest(
        scenes=["هذه الميزة تساعدك", "اطلب الآن"], cta="اطلب الآن", media=[str(screenshot), ""],
        style="clean", video_template=key, music="none", sfx=False,
    ))
    assert result.mp4[4:8] == b"ftyp" and (result.width, result.height) == (360, 640)


def test_claude_creator_keeps_the_handmade_reel_palette_and_grammar():
    from app.video.templates.claude_creator import AMBER, BG, TEAL, TEMPLATE

    frame = TemplateFrame(1080, 1920, 0, 5, 0.5, 3.0, (15, 118, 110), (245, 158, 11), rtl=True)
    image = TEMPLATE.background(frame)
    corner = image.getpixel((5, 5))[:3]
    assert all(abs(a - b) <= 4 for a, b in zip(corner, BG))  # dark navy stage (under a soft glow)
    hook = TEMPLATE.scene_look(frame, {})
    body = TEMPLATE.scene_look(replace(frame, index=2), {})
    cta = TEMPLATE.scene_look(replace(frame, index=4, is_cta=True), {})
    assert hook["emph"] == AMBER and body["emph"] == TEAL  # amber hook, teal body
    assert cta["pill"] == AMBER and cta["pill_fg"] == BG  # amber CTA pill, navy ink
    assert hook["fg"] == (255, 255, 255) and hook["transition"][0] == "punch"  # fast cuts


def test_maeen_brand_persists_claude_creator_with_claude_voice(client):
    pid = client.post("/api/v1/projects", json={"name": "معين"}).json()["id"]
    saved = client.put(f"/api/v1/projects/{pid}/brand",
                       json={"name": "معين", "video_template": "claude_creator", "video_voice": "muse"})
    assert saved.status_code == 200, saved.text
    brand = client.get(f"/api/v1/projects/{pid}/brand-brain").json()["brand"]
    assert brand["video_template"] == "claude_creator"
    assert brand["video_voice"] == "muse"


def test_mandatory_pinned_comment_is_unchanged():
    from app.api.integration_routes import PINNED_COMMENT

    assert PINNED_COMMENT == ("حمّل معين من هنا: https://getmaeen.com/ واكتب «تجربة» في تعليق "
                              "وأبعت لك كود النسخة التجريبية المجانية: 30 دقيقة معالجة بالذكاء الاصطناعي كل شهر.")


def test_claude_creator_presentation_grammar():
    from app.video.renderer import VideoRenderer
    from app.video.templates.claude_creator import TEMPLATE
    from app.video.templates.base import TemplateFrame
    look = TEMPLATE.scene_look(TemplateFrame(1080, 1920, 0, 4, 0, 3, (0,0,0), (0,0,0)), {})
    assert look["full_hook"] and look["phrase_captions"] and look["single_end"]
    words = [(i*.4, i*.4+.35, w) for i, w in enumerate(
        "سألني عميل كم ياخذ الدليل؟ كان ياخذ ساعات كتابة بيدي، والحين يطلع مرقمًا جاهزًا".split())]
    groups = VideoRenderer._word_groups(words, 900, 84, True, max_words=7, phrases=True)
    texts = [" ".join(w[2] for w in g[2]) for g in groups]
    assert texts[0].endswith("الدليل؟") and all(len(t.split()) <= 7 for t in texts)
    assert any("ساعات كتابة بيدي،" in t for t in texts)
