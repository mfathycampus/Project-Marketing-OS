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


NEW_KEYS = ("illustrated_story", "product_showcase", "editorial_premium")


def test_template_registry_exposes_current_and_three_additions():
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
