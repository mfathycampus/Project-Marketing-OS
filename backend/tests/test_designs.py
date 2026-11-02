import io
import json
import uuid

import httpx
import pytest

from app.config import settings
from app.designs.canva import oauth
from app.designs.canva.client import CanvaClient, CanvaError
from app.designs.canva.provider import CanvaProvider
import os

from app.designs.html_renderer import HtmlRenderer, RendererUnavailable, render_html
from app.designs.provider import DesignRequest, DesignResult
from app.designs.registry import DesignSpecError, build_values
from app.designs.service import DesignService
from app.models import ContentItem, DesignJob
from app.storage.local import LocalStorage
from tests.test_api import REQ, campaign_payload, make_project

PNG = b"\x89PNG\r\n\x1a\n"


class StubProvider:
    name = "stub"

    def __init__(self, fail=False):
        self.fail, self.calls = fail, 0

    def render(self, req):
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return DesignResult(png=PNG + b"x", width=1080, height=1080)


@pytest.fixture
def item_id(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())
    return uuid.UUID(client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).json()["items"][0]["id"])


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(str(tmp_path))


def test_build_values_trims_and_validates():
    v = build_values("offer_square", "H", "CTA", {"PRICE": "49 ريال", "description": "x" * 500})
    assert v["price"] == "49 ريال" and len(v["description"]) == 140
    with pytest.raises(DesignSpecError):
        build_values("offer_square", "", "CTA", {})
    with pytest.raises(DesignSpecError):
        build_values("nope", "H", "C", {})


def test_html_is_escaped_and_rtl():
    html = render_html(DesignRequest("offer_square", {"headline": "<script>x</script>", "cta": "اطلب"}))
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html and 'dir="rtl"' in html


@pytest.mark.chromium
def test_html_renderer_makes_real_png():
    """Needs Playwright's Chromium. Skipped on machines without it, except where REQUIRE_CHROMIUM=1 (CI)."""
    try:
        r = HtmlRenderer().render(DesignRequest("offer_square", {"headline": "عرض نهاية الأسبوع", "cta": "اطلب الآن", "price": "49 ريال"}))
    except RendererUnavailable as exc:
        if os.environ.get("REQUIRE_CHROMIUM") == "1":
            raise
        pytest.skip(f"Chromium not installed: {exc}")
    assert r.png.startswith(PNG) and (r.width, r.height) == (1080, 1080)


def test_responsive_platform_renderer_uses_target_layout():
    from PIL import Image
    from app.designs.pillow_renderer import PillowRenderer
    from app.designs.service import PLATFORM_SIZES

    values = {"headline": "عنوان واضح", "description": "وصف مختصر", "cta": "ابدأ الآن",
              "step_1": "الأولى", "step_2": "الثانية", "step_3": "الثالثة"}
    for platform, size in PLATFORM_SIZES.items():
        result = PillowRenderer().render(DesignRequest("steps_square", values, platform=platform, output_size=size))
        with Image.open(io.BytesIO(result.png)) as image:
            assert image.size == size


def test_pillow_renderer_accepts_image_focus_for_smart_crop(tmp_path):
    from PIL import Image
    from app.designs.pillow_renderer import PillowRenderer

    source = tmp_path / "wide.png"
    Image.new("RGB", (1200, 400), (40, 120, 80)).save(source)
    result = PillowRenderer().render(DesignRequest("offer_square", {"headline": "H", "cta": "C"}, image_path=str(source), image_focus=(0.9, 0.5)))
    assert result.png.startswith(PNG) and _png_size(result.png) == (1080, 1080)


def test_html_renderer_uses_image_focus_position():
    html = render_html(DesignRequest("offer_square", {"headline": "H", "cta": "C"}, image_path="x.png", image_focus=(0.2, 0.8)))
    assert "object-position:20.0% 80.0%" in html


def test_best_image_selection_prefers_content_match_and_shape():
    from app.designs.assets import choose_best_image

    selected = choose_best_image([
        {"id": "old", "kind": "image", "description": "شعار عام", "filename": "logo.png", "width": 900, "height": 200, "created_at": 2},
        {"id": "match", "kind": "image", "description": "لقطة شاشة لوحة الحملات", "filename": "campaign.png", "width": 1200, "height": 700, "created_at": 1},
    ], "تحليل أداء الحملات", "offer_square")
    assert selected and selected["id"] == "match"


def test_html_renderer_places_brand_logo(tmp_path):
    logo = tmp_path / "logo.png"
    from PIL import Image
    Image.new("RGBA", (40, 20), (255, 255, 255, 255)).save(logo)
    html = render_html(DesignRequest("offer_square", {"headline": "H", "cta": "C"}, logo=str(logo), logo_position="bottom_left"))
    assert "bottom:28px;left:28px" in html and "data:image/png;base64" in html


def test_service_happy_path_and_idempotency(client, session, item_id, storage):
    provider = StubProvider()
    svc = DesignService(session, provider, storage)
    a1 = svc.generate(item_id)
    assert session.get(ContentItem, item_id).status == "design_ready"
    # regenerate with identical inputs: no second render
    session.get(ContentItem, item_id).status = "design_ready"
    a2 = svc.generate(item_id)
    assert a1.id == a2.id and provider.calls == 1
    assert storage.get(a1.storage_key).startswith(PNG)


def test_service_failure_rolls_back_state(client, session, item_id, storage):
    with pytest.raises(RuntimeError):
        DesignService(session, StubProvider(fail=True), storage).generate(item_id)
    assert session.get(ContentItem, item_id).status == "ai_generated"
    assert session.query(DesignJob).one().status == "failed"


def test_design_api_end_to_end(client, item_id, monkeypatch, tmp_path):
    from app.api.design_routes import get_designer
    from app.main import app

    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    app.dependency_overrides[get_designer] = lambda: StubProvider()
    r = client.post(f"/api/v1/content-items/{item_id}/design")
    assert r.status_code == 200, r.text
    img = client.get(r.json()["image_url"])
    assert img.status_code == 200 and img.content.startswith(PNG)


def test_pkce_challenge_matches_verifier():
    import base64, hashlib
    v, c = oauth.generate_pkce()
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
    assert "code_challenge_method=s256" in oauth.authorize_url("st", c)


def canva_client(caps):
    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p.endswith("/users/me/capabilities"):
            return httpx.Response(200, json={"capabilities": caps})
        if p.endswith("/dataset"):
            return httpx.Response(200, json={"dataset": {"HEADLINE": {"type": "text"}, "CTA": {"type": "text"}}})
        if p.endswith("/autofills") and request.method == "POST":
            body = json.loads(request.content)
            assert body["data"]["HEADLINE"] == {"type": "text", "text": "H"}
            return httpx.Response(200, json={"job": {"id": "af1", "status": "in_progress"}})
        if p.endswith("/autofills/af1"):
            return httpx.Response(200, json={"job": {"id": "af1", "status": "success", "result": {"design": {"id": "D1", "url": "https://canva/d1"}}}})
        if p.endswith("/exports") and request.method == "POST":
            return httpx.Response(200, json={"job": {"id": "ex1", "status": "in_progress"}})
        if p.endswith("/exports/ex1"):
            return httpx.Response(200, json={"job": {"id": "ex1", "status": "success", "urls": ["https://files/x.png"]}})
        return httpx.Response(404)

    return CanvaClient("tok", httpx.Client(transport=httpx.MockTransport(handler)))


MAP = {"offer_square": {"brand_template_id": "BT1", "fields": {"headline": "HEADLINE", "cta": "CTA"}}}


def test_canva_blocks_without_autofill_capability():
    p = CanvaProvider(canva_client(["design"]), MAP)
    with pytest.raises(CanvaError, match="Autofill"):
        p.render(DesignRequest("offer_square", {"headline": "H", "cta": "C"}))


def test_canva_autofill_flow(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, content=PNG + b"canva"))
    p = CanvaProvider(canva_client(["autofill"]), MAP, interval_s=0)
    r = p.render(DesignRequest("offer_square", {"headline": "H", "cta": "C"}))
    assert r.png.endswith(b"canva") and r.external_url == "https://canva/d1" and r.external_job_id == "af1"


def test_canva_callback_reports_missing_encryption_key(client, monkeypatch):
    from app.api import design_routes

    design_routes._pending_oauth["st"] = "ver"
    monkeypatch.setattr(oauth, "exchange_code", lambda code, verifier: {"access_token": "a", "refresh_token": "r"})
    monkeypatch.setattr(settings, "encryption_key", "")  # missing key
    r = client.get("/api/v1/canva/callback", params={"code": "c", "state": "st"})
    assert r.status_code == 500 and "ENCRYPTION_KEY" in r.json()["detail"]


def test_canva_callback_reports_exchange_failure(client, monkeypatch):
    from app.api import design_routes

    design_routes._pending_oauth["st2"] = "ver"

    def boom(code, verifier):
        raise httpx.HTTPStatusError("x", request=httpx.Request("POST", "https://x"),
                                    response=httpx.Response(401, text='{"error":"invalid_client"}'))

    monkeypatch.setattr(oauth, "exchange_code", boom)
    r = client.get("/api/v1/canva/callback", params={"code": "c", "state": "st2"})
    assert r.status_code == 502 and "invalid_client" in r.json()["detail"]


def test_settings_tolerate_quoted_and_commented_keys():
    from app.config import Settings

    s = Settings(encryption_key='  "abc="   # python -c ...', _env_file=None)
    assert s.encryption_key == "abc="


def test_encryption_accepts_malformed_key_by_deriving(monkeypatch):
    from app.designs.canva import crypto

    monkeypatch.setattr(settings, "encryption_key", "xm06qvBVllUnOJevxijv6NGI6MVxdJeEtX6zG7ePUSs")  # 43 chars
    assert crypto.decrypt(crypto.encrypt("token")) == "token"


def test_canva_service_handles_naive_expiry_from_sqlite(session, monkeypatch):
    from datetime import datetime, timedelta

    from app.designs.canva import service as canva_service
    from app.models import CanvaConnection

    monkeypatch.setattr(settings, "encryption_key", "k" * 32)
    conn = canva_service.save_tokens(session, {"access_token": "a", "refresh_token": "r", "expires_in": 3600})
    conn.expires_at = datetime.utcnow() + timedelta(hours=1)  # naive, as SQLite returns it
    session.commit()
    assert canva_service.get_client(session).headers["Authorization"] == "Bearer a"


def test_canva_template_discovery_endpoints(client, monkeypatch):
    from app.api import design_routes

    class FakeClient:
        def list_brand_templates(self):
            return [{"id": "BT1", "title": "Offer", "extra": "x"}]

        def brand_template_dataset(self, tid):
            return {"HEADLINE": {"type": "text"}, "CTA": {"type": "text"}, "LOGO": {"type": "image"}}

    monkeypatch.setattr(design_routes.canva_service, "get_client", lambda session: FakeClient())
    assert client.get("/api/v1/canva/brand-templates").json() == [{"id": "BT1", "title": "Offer"}]
    r = client.get("/api/v1/canva/brand-templates/BT1/dataset", params={"template_key": "offer_square"}).json()
    assert r["template_map_entry"] == {"offer_square": {"brand_template_id": "BT1", "fields": {"headline": "HEADLINE", "cta": "CTA"}}}


def test_relative_sqlite_path_is_anchored_to_backend_dir():
    from app.config import _BACKEND, Settings

    s = Settings(database_url="sqlite:///./marketing.db", _env_file=None)
    assert s.database_url == "sqlite:///" + (_BACKEND / "marketing.db").as_posix()
    assert Settings(database_url="sqlite://", _env_file=None).database_url == "sqlite://"
    assert Settings(database_url="postgresql+psycopg://u:p@h/db", _env_file=None).database_url.startswith("postgresql")


def test_auto_migrate_creates_tables_on_fresh_sqlite(tmp_path, monkeypatch):
    import sqlite3

    from app import migrate

    db = tmp_path / "fresh.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db.as_posix()}")
    assert migrate.auto_migrate_if_sqlite() is True
    tables = {r[0] for r in sqlite3.connect(db).execute("select name from sqlite_master where type='table'")}
    assert {"design_jobs", "projects", "content_status_history"} <= tables


def test_renderer_explains_missing_playwright(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)  # makes `from playwright.sync_api import ...` fail
    with pytest.raises(RuntimeError, match="playwright install chromium"):
        HtmlRenderer().render(DesignRequest("offer_square", {"headline": "h", "cta": "c"}))


def test_renderer_explains_missing_chromium(monkeypatch):
    from app.designs import html_renderer

    class Chromium:
        def launch(self, **kw):
            raise Exception("Executable doesn't exist at C:\\\\x")

    monkeypatch.setattr(html_renderer.glob, "glob", lambda *a, **k: [])
    with pytest.raises(RuntimeError, match="Chromium"):
        html_renderer._launch(type("P", (), {"chromium": Chromium()})())


def _png_size(data):
    from PIL import Image
    import io

    return Image.open(io.BytesIO(data)).size


@pytest.mark.parametrize("key,size", [("offer_square", (1080, 1080)), ("quote_square", (1080, 1080)),
                                      ("announcement_story", (1080, 1920)), ("problem_solution_square", (1080, 1080)),
                                      ("steps_square", (1080, 1080))])
def test_pillow_renderer_needs_no_browser(monkeypatch, key, size):
    import sys

    from app.designs.pillow_renderer import PillowRenderer

    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    vals = {"headline": "خصم 30% على جميع الوجبات هذا الأسبوع فقط " * 2, "price": "49 ريال",
            "description": "اطلب الآن عبر Maeen App " * 5, "cta": "اطلب الآن"}
    res = PillowRenderer().render(DesignRequest(key, vals, brand_name="مطاعم المذاق", primary_color="not-a-color"))
    assert res.png.startswith(b"\x89PNG") and _png_size(res.png) == size == (res.width, res.height)


def test_pillow_renderer_without_raqm_uses_reshaper(monkeypatch):
    from app.designs import pillow_renderer

    monkeypatch.setattr(pillow_renderer, "HAS_RAQM", False)
    text, kw = pillow_renderer._shape("مرحبا", rtl=True)
    assert kw == {} and text != "مرحبا"  # reshaped into presentation forms + visual order
    res = pillow_renderer.PillowRenderer().render(DesignRequest("offer_square", {"headline": "مرحبا", "cta": "اطلب"}))
    assert res.png.startswith(b"\x89PNG")


def test_auto_renderer_falls_back_to_pillow_when_playwright_missing(monkeypatch):
    import sys

    from app.designs import factory

    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    monkeypatch.setattr(factory.AutoRenderer, "chromium_ok", None)
    monkeypatch.setattr(factory.settings, "design_provider", "html")  # old .env value still gets the fallback
    provider = factory.get_design_provider()
    res = provider.render(DesignRequest("offer_square", {"headline": "h", "cta": "c"}))
    assert res.png.startswith(b"\x89PNG")
    assert factory.AutoRenderer.chromium_ok is False and "playwright" in factory.AutoRenderer.last_error


def test_auto_renderer_survives_one_off_chromium_crash(monkeypatch):
    from app.designs import factory

    def boom(self, req):
        raise RuntimeError("Target page, context or browser has been closed")

    monkeypatch.setattr(factory.HtmlRenderer, "render", boom)
    monkeypatch.setattr(factory.AutoRenderer, "chromium_ok", None)
    res = factory.AutoRenderer().render(DesignRequest("quote_square", {"headline": "h"}))
    assert res.png.startswith(b"\x89PNG") and factory.AutoRenderer.chromium_ok is None


def test_designs_health_endpoint(client):
    body = client.get("/api/v1/designs/health").json()
    assert body["pillow_ready"] is True and body["python"]
    assert body["arabic_shaping"] in ("raqm", "arabic-reshaper")


def test_pro_templates_escape_text_and_adapt_layout(tmp_path):
    from PIL import Image
    from app.designs.pro_templates import build_html, layout_for

    white = tmp_path / "w.png"
    Image.new("RGBA", (200, 80), (255, 255, 255, 255)).save(white)
    dark = tmp_path / "d.png"
    Image.new("RGBA", (200, 80), (10, 10, 10, 255)).save(dark)
    req = DesignRequest("steps_square", {"headline": "<script>x</script>", "cta": "C", "step_1": "a"},
                        logo=str(dark), logo_light=str(white))
    html = build_html(req, 1080, 1350)
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html
    import base64
    assert base64.b64encode(white.read_bytes()).decode()[:40] in html  # white logo on the dark template
    assert layout_for(1200, 627, True) == "wide" and layout_for(1080, 1920, True) == "tall"
    assert layout_for(1080, 1080, True) == "square" and layout_for(1080, 1080, False) == "stack"


def test_rendering_happens_with_no_pending_database_writes(client, session, item_id, storage):
    """Rendering takes seconds to minutes: if a write were pending it would hold SQLite's lock the whole time
    and every other writer (workers, API) would fail with "database is locked"."""
    seen = []

    class Watching(StubProvider):
        def render(self, req):
            seen.append(bool(session.new or session.dirty or session.deleted))
            return super().render(req)

        def render_platform(self, req):
            seen.append(bool(session.new or session.dirty or session.deleted))
            return DesignResult(png=PNG + b"p", width=req.output_size[0], height=req.output_size[1])

    DesignService(session, Watching(), storage).generate(item_id, force=True)
    assert seen and not any(seen)
    assert session.get(ContentItem, item_id).status == "design_ready"
