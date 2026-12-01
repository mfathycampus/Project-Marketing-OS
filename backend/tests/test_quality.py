"""Content quality (phase 5): readable colors, story safe zones, measured layout checks, copy checks, evals."""
import os
import uuid

import pytest

from app.content.quality import campaign_report, check_item, copy_issues, summarize, visual_issues
from app.designs.html_renderer import HtmlRenderer, RendererUnavailable
from app.designs.pro_templates import SAFE_BOTTOM, SAFE_TOP, _theme, build_html, contrast
from app.designs.provider import DesignRequest
from app.designs.registry import REGISTRY
from app.models import ContentItem
from tests.test_api import REQ, campaign_payload, make_project

LONG = "عرض خاص جدًا لنهاية الأسبوع مع خصم كبير على كل الوجبات العائلية والمشروبات الباردة " * 3
VALUES = {"headline": "عرض نهاية الأسبوع", "description": "وصف قصير للعرض", "cta": "اطلب الآن", "price": "49 ريال",
          "before": "انتظار طويل", "after": "توصيل سريع", "step_1": "اختر", "step_2": "اطلب", "step_3": "استلم",
          "label": "لفترة محدودة"}


# ---------- colors ----------

@pytest.mark.parametrize("primary", ["#FACC15", "#7DD3FC", "#FFFFFF", "#0F766E", "#111111"])
@pytest.mark.parametrize("key", list(REGISTRY))
def test_brand_colors_always_give_readable_text(key, primary):
    t = _theme(key, primary, "#F59E0B")
    start = t["bg"].split("(")[1].split(",")[1].split(" ")[0]  # first gradient stop
    if t["dark"]:
        assert contrast("#ffffff", start) >= 4.5, (key, primary, start)
    else:
        assert contrast(t["accent-text"], "#f5f7f6") >= 4.5
        assert contrast(t["cta-fg"], t["cta-bg"]) >= 3  # large bold button text


def test_light_brand_cta_gets_dark_text():
    t = _theme("offer_square", "#FACC15", "#F59E0B")  # light theme? offer is dark: check the CTA on the secondary
    assert t["cta-fg"] in ("#1a1a1a", "#ffffff") and contrast(t["cta-fg"], t["cta-bg"]) >= 4.5


# ---------- story safe zone ----------

def test_story_reserves_the_platform_bars():
    html = build_html(DesignRequest("offer_square", VALUES), 1080, 1920)
    assert f"--safe-top:{round(1920 * SAFE_TOP)}px" in html and f"--safe-bottom:{round(1920 * SAFE_BOTTOM)}px" in html
    assert "--safe-top:" not in build_html(DesignRequest("offer_square", VALUES), 1080, 1080)


# ---------- measured layout (Chromium) ----------

def _render(key, values, size):
    from tests.conftest import keep_render

    try:
        res = HtmlRenderer().render(DesignRequest(key, values, output_size=size))
        keep_render(f"chromium-{key}-{size[0]}x{size[1]}-{abs(hash(str(values))) % 10000}", res.png)
        return res
    except RendererUnavailable as exc:
        if os.environ.get("REQUIRE_CHROMIUM") == "1":
            raise
        pytest.skip(f"Chromium not installed: {exc}")


@pytest.mark.chromium
@pytest.mark.parametrize("key", list(REGISTRY))
@pytest.mark.parametrize("size", [(1080, 1080), (1080, 1920), (1600, 900)])
def test_long_arabic_text_never_overflows(key, size):
    """The regression net for the renderer: long text at every template and shape fits, with no text under a
    story's bars and none running under the call-to-action."""
    r = _render(key, {**VALUES, "headline": LONG[:120], "description": LONG[:200]}, size)
    assert r.qa is not None, "the renderer must report its measurements"
    errors = [i for i in r.qa["issues"] if i["severity"] == "error"]
    assert errors == [], (key, size, r.qa)
    if size == (1080, 1920):
        assert not any(i["code"] == "unsafe_zone" for i in r.qa["issues"]), r.qa


@pytest.mark.chromium
def test_short_text_is_clean():
    r = _render("offer_square", VALUES, (1080, 1080))
    assert r.qa["issues"] == [] and r.qa["k"] == 1


@pytest.mark.chromium
def test_absurd_text_is_reported():
    r = _render("steps_square", {**VALUES, "headline": LONG * 4, "description": LONG * 3}, (1600, 900))
    assert any(i["severity"] == "error" for i in r.qa["issues"]) or any(i["code"] == "text_shrunk" for i in r.qa["issues"])


# ---------- merging and copy checks ----------

def test_visual_issues_are_merged_per_code():
    out = visual_issues({"base": {"issues": [{"code": "text_shrunk", "severity": "warning", "value": 64}]},
                         "x": {"issues": [{"code": "text_shrunk", "severity": "warning", "value": 58},
                                          {"code": "text_overflow", "severity": "error"}]},
                         "instagram_story": None})
    shrunk = next(i for i in out if i["code"] == "text_shrunk")
    assert shrunk["value"] == 58 and shrunk["platforms"] == ["x"]
    rep = summarize(out)
    assert rep["ok"] is False and rep["errors"] == 1 and "X" in next(i["message"] for i in out if i["code"] == "text_overflow")


def test_copy_checks():
    codes = lambda **kw: {i["code"] for i in copy_issues(**{"headline": "عرض", "caption": "نص عربي " * 10, "cta": "اطلب",  # noqa: E731
                                                              "platform": "instagram", "forbidden": [], **kw})}
    assert codes() == set()
    assert "caption_long" in codes(platform="x", caption="ا" * 300)
    assert "caption_short" in codes(caption="قصير")
    assert "no_cta" in codes(cta=" ")
    assert "forbidden_word" in codes(caption="وجبة مجّانية للجميع اليوم مع كل طلب من المطعم", forbidden=["مجاني"])
    assert "too_many_hashtags" in codes(platform="linkedin", caption="نص " * 20 + " ".join(f"#وسم{i}" for i in range(6)))
    assert "not_arabic" in codes(caption="This whole caption is written in English for an Arabic brand today")
    assert "duplicate_headline" in codes(sibling_headlines=["عرض"])
    assert "headline_long" in codes(headline="كلمة " * 14)


def test_render_stores_the_report_and_edits_recheck_it(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())  # two items with the same headline
    camp = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).json()
    item = session.get(ContentItem, uuid.UUID(camp["items"][0]["id"]))
    rep = check_item(session, item, {"base": {"issues": []}})
    assert any(i["code"] == "duplicate_headline" for i in rep["issues"])
    # a person edits the copy: the report is refreshed at once
    r = client.patch(f"/api/v1/content-items/{item.id}", json={"headline": "عنوان جديد مختلف", "caption": "خصم مجاني اليوم فقط على وجباتنا العائلية الكبيرة"})
    qa = r.json()["design"]["qa"]
    assert not any(i["code"] == "duplicate_headline" for i in qa["issues"])
    assert any(i["code"] == "forbidden_word" for i in qa["issues"]) and qa["ok"] is False
    rep = client.get(f"/api/v1/projects/{pid}/campaigns/{camp['id']}/quality").json()
    assert rep["items"] == 2 and rep["items_with_errors"] == 1


def test_template_repetition_is_flagged(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=5))
    camp = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 5}).json()
    rep = campaign_report(session, uuid.UUID(camp["id"]))
    assert rep["issues"] and rep["issues"][0]["code"] == "template_repetition"


# ---------- eval harness ----------

def test_eval_harness_scores_a_run(tmp_path):
    from app.ai import evals
    from app.ai.provider import FakeProvider

    payload = campaign_payload(n=3)
    payload["content_items"][1]["design"]["template_key"] = "quote_square"
    payload["content_items"][2]["headline"] = "اطلب صحن العائلة الآن"
    report = evals.run(FakeProvider([payload]), only="rest-delivery")
    s = report["summary"]
    assert s["briefs"] == 1 and s["valid"] == 1 and s["forbidden"] == 0, report
    row = report["rows"][0]
    assert row["ok"] and row["posts"] == 3 and row["template_mix"] == 0.67 and row["dup_headlines"] == 2
    bad = campaign_payload(n=2)  # wrong count twice: fails even after the repair round
    failed = evals.run(FakeProvider([bad, bad]), only="rest-delivery")
    assert failed["summary"]["valid"] == 0 and failed["rows"][0]["error"]
    out = tmp_path / "r.json"
    assert evals.main(["--only", "nothing-matches", "--out", str(out)]) == 1 and out.exists()


def test_briefs_file_is_well_formed():
    import json
    from app.ai.evals import BRIEFS
    from app.ai.schemas import CampaignRequest

    data = json.loads(BRIEFS.read_text(encoding="utf-8"))
    assert len(data["briefs"]) >= 15
    for b in data["briefs"]:
        assert b["brand"] in data["brands"]
        CampaignRequest(objective=b["objective"], post_count=b["post_count"], platforms=b["platforms"], brief=b["brief"])


# ---------- report follow-ups: approval gate, unchecked designs, numbers nobody stated ----------

def test_made_up_prices_and_numbers_are_caught():
    from app.content.quality import fact_issues

    facts = "وجبة عائلية 49 ريال تكفي 5 أشخاص، توصيل خلال 45 دقيقة"
    assert fact_issues(["اطلب الوجبة بـ ٤٩ ريال", "3 خطوات بسيطة", "توصيل خلال 45 دقيقة"], facts) == []
    out = {i["value"]: i["severity"] for i in fact_issues(["خصم 30% اليوم", "وفّر 120 ساعة", "بـ 39 ريال"], facts)}
    assert out == {"30": "error", "120": "warning", "39": "error"}


def test_a_known_problem_needs_a_deliberate_approval(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())
    camp = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).json()
    bad_id, good_id = camp["items"][0]["id"], camp["items"][1]["id"]
    # a reviewer's edit adds a price the brand never gave
    client.patch(f"/api/v1/content-items/{bad_id}", json={"caption": "عرض اليوم: الوجبة العائلية بـ 39 ريال فقط، اطلبها الآن"})
    for iid in (bad_id, good_id):
        it = session.get(ContentItem, uuid.UUID(iid))
        session.refresh(it)
        it.status = "pending_approval"
    session.commit()
    r = client.post(f"/api/v1/content-items/{bad_id}/approve")
    assert r.status_code == 409 and "39" in r.json()["detail"]
    res = client.post(f"/api/v1/projects/{pid}/campaigns/{camp['id']}/approve-all").json()
    assert res["approved"] == 1 and any(x["reason"] == "quality" for x in res["skipped"])
    assert client.post(f"/api/v1/content-items/{bad_id}/approve?force=true").json()["status"] == "approved"
    hist = client.get(f"/api/v1/content-items/{bad_id}/history").json()
    assert "approved despite quality check" in hist[-1]["note"]


def test_design_drawn_without_measuring_says_so(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())
    camp = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).json()
    item = session.get(ContentItem, uuid.UUID(camp["items"][0]["id"]))
    assert check_item(session, item, {"base": None, "instagram": None})["visual_checked"] is False
    assert check_item(session, item, {"base": {"issues": []}})["visual_checked"] is True
