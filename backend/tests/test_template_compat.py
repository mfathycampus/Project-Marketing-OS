"""Every layout draws with only its required fields (all optional ones empty), in every platform size; and posts
saved by older versions (no template, upper-case keys, a structured layout without its fields, no design at all)
still open and re-render. Pillow only: fast, no browser (the Chromium checks live in test_quality/test_designs)."""
import io
import uuid

import pytest
from PIL import Image

from app.designs.pillow_renderer import PillowRenderer
from app.designs.pro_templates import build_html
from app.designs.provider import DesignRequest
from app.designs.registry import DEFAULT_TEMPLATE, REGISTRY, build_values, legacy_template
from app.designs.service import PLATFORM_SIZES

pytestmark = pytest.mark.pillow

REQUIRED = {"headline": "عنوان قصير", "cta": "اطلب الآن", "before": "قبل: ساعات", "after": "بعد: دقيقة",
            "step_1": "سجّل", "step_2": "اختر", "step_3": "انشر"}


def minimal(key: str) -> dict:
    return {f.name: REQUIRED[f.name] for f in REGISTRY[key].fields if f.required}


def cta(key: str) -> str:
    return REQUIRED["cta"] if any(f.name == "cta" and f.required for f in REGISTRY[key].fields) else ""


@pytest.mark.parametrize("key", sorted(REGISTRY))
def test_only_required_fields_draw_in_every_size(key):
    values = build_values(key, REQUIRED["headline"], cta(key), minimal(key))
    assert set(values) == {f.name for f in REGISTRY[key].fields if f.required}  # every optional one is empty
    for platform, size in {**PLATFORM_SIZES, "reel_cover": (1080, 1920)}.items():
        res = PillowRenderer().render_platform(DesignRequest(key, values, platform=platform, output_size=size))
        from tests.conftest import keep_render

        keep_render(f"pillow-minimal-{key}-{platform}", res.png)
        with Image.open(io.BytesIO(res.png)) as im:
            assert im.size == size
            assert im.convert("L").getextrema()[0] < im.convert("L").getextrema()[1]  # not a blank canvas


@pytest.mark.parametrize("key", sorted(REGISTRY))
def test_empty_optional_fields_leave_no_empty_boxes_in_html(key):
    values = build_values(key, REQUIRED["headline"], cta(key), minimal(key))
    html = build_html(DesignRequest(key, values), 1080, 1080)
    for empty in ("<p></p>", '<div class="price"></div>', '<div class="label"></div>', '<div class="footer"></div>',
                  "None", '<img class="hero" src="">'):
        assert empty not in html, (key, empty)


def test_old_posts_are_drawn_with_a_layout_that_fits_their_data():
    assert legacy_template(None, "عنوان", "اطلب", {}) == (DEFAULT_TEMPLATE, "no_template")
    assert legacy_template("story_v0", "عنوان", "اطلب", {}) == (DEFAULT_TEMPLATE, "unknown_template")
    assert legacy_template("steps_square", "عنوان", "اطلب", {"description": "x"}) == (DEFAULT_TEMPLATE, "missing_fields")
    assert legacy_template("steps_square", "عنوان", "اطلب", {"STEP_1": "a", "Step_2": "b", "step_3": "c"}) == \
        ("steps_square", "")  # old upper/mixed-case keys still count
    assert legacy_template("offer_square", "", "اطلب", {})[0] == "offer_square"  # a truly incomplete post: reported


def test_an_old_post_still_renders(client, fake_llm, session):
    from app.designs.pillow_renderer import PillowRenderer as P
    from app.designs.service import DesignService
    from app.models import ContentItem
    from app.voice_studio import lines_for
    from tests.test_api import REQ, campaign_payload, make_project

    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    item = session.get(ContentItem, uuid.UUID(iid))
    for design in ({"fields": {"PRICE": "49 ريال"}}, {"template_key": "steps_square"}, None,
                   {"template_key": "problem_solution_square", "fields": {"description": "قديم"}, "look": "classic"}):
        item.design, item.status = design, "ai_generated"
        session.commit()
        asset = DesignService(session, P()).generate(item.id, force=True)
        assert asset.width == 1080
        session.refresh(item)
        assert item.design.get("template_key") == (design or {}).get("template_key")  # the saved choice is kept
        assert lines_for(item)[0]  # the voice studio can read its lines too


def test_the_preview_still_explains_a_layout_without_its_fields(client, fake_llm):
    from tests.test_api import REQ, campaign_payload, make_project

    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    r = client.post(f"/api/v1/content-items/{iid}/preview", json={"template_key": "steps_square"})
    assert r.status_code == 422 and "حقول" in r.json()["detail"]
