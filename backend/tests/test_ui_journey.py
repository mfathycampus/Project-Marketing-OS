"""The whole app in a real browser, on a phone and on a desktop: every page opens without a script error and
without sideways scrolling on the phone, and the main journey (log in -> today -> project -> campaign -> approve)
works by clicking. Needs Playwright's Chromium (skipped without it, except where REQUIRE_CHROMIUM=1 — CI)."""
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
PAGES = ["", "studio", "media", "system", "users", "audit", "account"]
TABS = ["autopilot", "approvals", "comments", "voice", "campaigns", "calendar", "publish", "results", "brand"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        if os.environ.get("REQUIRE_CHROMIUM") == "1":
            raise
        pytest.skip("playwright not installed")
    tmp = tmp_path_factory.mktemp("ui")
    db = tmp / "ui.db"
    port = _free_port()
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db}", "AI_PROVIDER": "fake", "WORKER_ENABLED": "false",
           "WORKERS_EXTERNAL": "false", "APP_USER": "admin", "APP_PASSWORD": "ui-test-pass-123", "PUBLIC_BASE_URL": "",
           "STORAGE_DIR": str(tmp / "storage"), "MEDIA_DIR": str(tmp / "media")}
    from datetime import datetime, timezone
    (tmp / "backup-status.json").write_text(  # the System page explains a failed off-site copy
        '{"at": "' + datetime.now(timezone.utc).isoformat() + '", "kind": "daily", "offsite": "failed", "files": 1, "remote": "gdrive", '
        '"error": "ERROR : oauth2: \\"invalid_grant\\" \\"Token has been expired or revoked.\\""}', encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)], cwd=BACKEND, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    import httpx
    for _ in range(80):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.25)
    else:
        proc.kill()
        pytest.fail("server did not start: " + proc.stderr.read().decode()[-2000:])
    pid = _seed(db)
    yield f"http://127.0.0.1:{port}", pid
    proc.terminate()
    proc.wait(10)


def _seed(db: Path) -> str:
    """A project with a brand, a campaign of two posts waiting for approval (one with a quality problem)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models import BrandProfile, Campaign, CommentRule, ContentItem, Project, SocialComment

    eng = create_engine(f"sqlite:///{db}")
    with Session(eng) as s:
        p = Project(name="معين")
        s.add(p)
        s.flush()
        s.add(BrandProfile(project_id=p.id, name="معين", tone="ودية", language="ar"))
        c = Campaign(id=uuid.uuid4(), project_id=p.id, name="حملة تجربة", objective="leads", strategy="", duration_days=7)
        s.add(c)
        s.flush()
        for i, (headline, qa) in enumerate([("سجّل مرة ومعين يكتب الدليل", {"ok": True, "issues": [], "visual_checked": True}),
                                            ("عرض بسعر غير معروف", {"ok": False, "errors": 1, "warnings": 0, "visual_checked": True,
                                             "issues": [{"code": "unknown_price", "severity": "error", "kind": "copy",
                                                         "message": "سعر غير موجود: «39»"}]})]):
            s.add(ContentItem(project_id=p.id, campaign_id=c.id, platform="instagram", day_offset=i, headline=headline,
                              caption="نص المنشور للتجربة " * 3, cta="جرّب الآن", status="pending_approval",
                              design={"template_key": "offer_square", "fields": {}, "qa": qa}))
        s.add(SocialComment(project_id=p.id, platform="instagram", external_id="C1", author_name="sara",
                            text="البرنامج بيشتغل على الماك؟", status="draft", kind="question",
                            reply_text="أهلًا سارة! حاليًا على ويندوز، وبنبعتلك التفاصيل في الخاص"))
        s.add(CommentRule(project_id=p.id, keyword="معين", message="رابط التجربة: https://example.com",
                          public_reply="بعتنالك رسالة خاصة 📩"))
        s.commit()
        return str(p.id)


def _browse(base, pid, viewport, check_overflow):
    from playwright.sync_api import sync_playwright

    errors, overflow = [], []
    with sync_playwright() as pw:
        from app.designs.html_renderer import _launch
        b = _launch(pw)
        page = b.new_page(viewport=viewport)
        page.on("pageerror", lambda e: errors.append(f"{page.url}: {e}"))
        page.goto(f"{base}/ui/")
        page.fill("input[autocomplete=username], input >> nth=0", "admin")
        page.fill("input[type=password]", "ui-test-pass-123")
        page.keyboard.press("Enter")
        page.wait_for_selector("text=اليوم", timeout=10000)
        urls = [f"#/{p}" for p in PAGES] + [f"#/p/{pid}/{t}" for t in TABS]
        for u in urls:
            page.goto(f"{base}/ui/{u}")
            page.wait_for_timeout(700)
            if check_overflow:
                w = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
                if w[0] > w[1] + 2:
                    overflow.append(f"{u}: page is {w[0]}px wide on a {w[1]}px screen")
            if os.environ.get("UI_SHOTS"):
                page.screenshot(path=f"{os.environ['UI_SHOTS']}/{viewport['width']}-{u.strip('#/').replace('/', '_') or 'home'}.png", full_page=True)
        b.close()
    return errors, overflow


@pytest.mark.chromium
def test_every_page_opens_on_a_phone_without_sideways_scroll(server):
    base, pid = server
    errors, overflow = _browse(base, pid, {"width": 390, "height": 844}, check_overflow=True)
    assert errors == [] and overflow == []


@pytest.mark.chromium
def test_every_page_opens_on_a_desktop(server):
    base, pid = server
    errors, _ = _browse(base, pid, {"width": 1280, "height": 800}, check_overflow=False)
    assert errors == []


@pytest.mark.chromium
def test_journey_today_to_approval_on_a_phone(server):
    from playwright.sync_api import sync_playwright

    base, pid = server
    with sync_playwright() as pw:
        from app.designs.html_renderer import _launch
        b = _launch(pw)
        page = b.new_page(viewport={"width": 390, "height": 844})
        page.goto(f"{base}/ui/")
        page.fill("input >> nth=0", "admin")
        page.fill("input[type=password]", "ui-test-pass-123")
        page.keyboard.press("Enter")
        page.wait_for_selector("text=منشور مستني اعتمادك")  # today's to-do
        page.click("text=☰")
        assert page.is_visible(".drawer >> text=حالة النظام")  # the phone menu has every page
        page.click(".drawer >> text=الرئيسية")
        page.click("text=منشور مستني اعتمادك")  # straight to everything waiting, from any campaign
        page.wait_for_selector("text=سجّل مرة ومعين يكتب الدليل")
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        page.click(".card.item:has-text('عرض بسعر غير معروف') >> text=اعتماد")
        page.wait_for_timeout(300)
        assert dialogs and "39" in dialogs[0]  # a known problem asks before approving
        page.click(".card.item:has-text('سجّل مرة ومعين يكتب الدليل') >> text=اعتماد")
        page.wait_for_selector("text=سجّل مرة ومعين يكتب الدليل", state="detached", timeout=8000)  # approved: off the list
        page.click(".tabs >> text=الحملات")
        page.click("text=حملة تجربة")
        page.wait_for_selector(".card.item:has-text('سجّل مرة ومعين يكتب الدليل') >> text=معتمد", timeout=8000)
        b.close()


@pytest.mark.chromium
def test_editor_previews_a_new_look_before_saving(server):
    from playwright.sync_api import sync_playwright

    from app.designs.html_renderer import _launch

    base, pid = server
    with sync_playwright() as pw:
        b = _launch(pw)
        for vp in ({"width": 1280, "height": 900}, {"width": 390, "height": 844}):
            page = b.new_page(viewport=vp)
            page.goto(f"{base}/ui/")
            page.fill("input >> nth=0", "admin")
            page.fill("input[type=password]", "ui-test-pass-123")
            page.keyboard.press("Enter")
            page.wait_for_selector("text=اليوم")
            page.goto(f"{base}/ui/#/p/{pid}/approvals")
            page.click(".card.item >> text=تعديل >> nth=0")
            page.wait_for_selector(".shot img", timeout=30000)  # the preview is drawn on open
            first = page.get_attribute(".shot img", "src")
            page.click(".look >> text=كريمي")
            for _ in range(120):  # the new look is drawn (a new picture replaces the first one)
                if page.get_attribute(".shot img", "src") != first:
                    break
                page.wait_for_timeout(250)
            assert page.get_attribute(".shot img", "src") != first
            if os.environ.get("UI_SHOTS"):
                page.wait_for_timeout(300)
                page.screenshot(path=f"{os.environ['UI_SHOTS']}/editor-{vp['width']}.png")
            page.close()
        b.close()


@pytest.mark.chromium
def test_comments_tab_shows_the_draft_and_the_keyword_rule(server):
    from playwright.sync_api import sync_playwright

    from app.designs.html_renderer import _launch

    base, pid = server
    with sync_playwright() as pw:
        b = _launch(pw)
        page = b.new_page(viewport={"width": 390, "height": 844})
        page.goto(f"{base}/ui/")
        page.fill("input >> nth=0", "admin")
        page.fill("input[type=password]", "ui-test-pass-123")
        page.keyboard.press("Enter")
        page.wait_for_selector("text=تعليق مستني ردك")  # on the home page
        page.goto(f"{base}/ui/#/p/{pid}/comments")
        page.wait_for_selector("text=البرنامج بيشتغل على الماك؟")
        assert "حاليًا على ويندوز" in page.input_value(".comment textarea")
        assert page.is_visible("text=«معين»")
        if os.environ.get("UI_SHOTS"):
            page.screenshot(path=f"{os.environ['UI_SHOTS']}/comments-390.png", full_page=True)
        b.close()


@pytest.mark.chromium
def test_system_page_explains_backup_and_offers_telegram_setup(server):
    from playwright.sync_api import sync_playwright

    from app.designs.html_renderer import _launch

    base, pid = server
    with sync_playwright() as pw:
        b = _launch(pw)
        for vp in ({"width": 390, "height": 844}, {"width": 1280, "height": 900}):
            page = b.new_page(viewport=vp)
            page.goto(f"{base}/ui/")
            page.fill("input >> nth=0", "admin")
            page.fill("input[type=password]", "ui-test-pass-123")
            page.keyboard.press("Enter")
            page.wait_for_selector("text=اليوم")
            page.goto(f"{base}/ui/#/system")
            page.wait_for_selector("text=reconnect gdrive:")
            assert page.is_visible("text=دوّر على محادثتي")
            if os.environ.get("UI_SHOTS"):
                page.screenshot(path=f"{os.environ['UI_SHOTS']}/system-{vp['width']}.png", full_page=True)
            page.close()
        b.close()
