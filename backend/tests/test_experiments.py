"""A/B tests of the hook and the call to action across posts."""
import uuid
from collections import Counter
from datetime import date, datetime

from app.insights import experiments as ex
from app.models import Campaign, ContentItem, PostMetric, Publication
from tests.test_api import REQ, campaign_payload, make_project


def _campaign(session, pid):
    c = Campaign(project_id=pid, name="c", objective="o", brief="", strategy="s", duration_days=7, start_date=date.today())
    session.add(c)
    session.flush()
    return c


def published(session, pid, cid, platform, hook, cta, reach, likes, story=None):
    it = ContentItem(project_id=pid, campaign_id=cid, type="social_post", platform=platform, day_offset=0,
                     planned_date=date.today(), headline="h", caption="c", cta="x", status="approved",
                     design={"template_key": "offer_square", "hook_style": hook, "cta_style": cta,
                             **({"story_format": story} if story else {})})
    session.add(it)
    session.flush()
    pub = Publication(content_item_id=it.id, project_id=pid, platform=platform, provider="manual",
                      status="published", scheduled_at=datetime(2030, 1, 1), published_at=datetime(2030, 1, 1),
                      attempts=0)
    session.add(pub)
    session.flush()
    session.add(PostMetric(publication_id=pub.id, project_id=pid, source="manual", reach=reach, likes=likes))
    session.flush()


def test_without_results_every_style_gets_a_turn(client, session):
    pid = uuid.UUID(make_project(client))
    plans = ex.assign(session, pid, 6, seed="s")
    assert sorted(p["hook_style"] for p in plans) == sorted(k for k, _, _ in ex.HOOK_STYLES)
    assert len({p["cta_style"] for p in plans[:4]}) == 4


def test_a_campaign_carries_its_test_to_the_model_and_the_posts(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=2))
    items = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).json()["items"]
    sent = fake_llm.calls[0].user_message
    assert "hook:" in sent and "cta:" in sent
    stored = [session.get(ContentItem, uuid.UUID(i["id"])).design for i in items]
    assert all(d["hook_style"] in ex.LABELS["hook_style"] and d["cta_style"] in ex.LABELS["cta_style"] for d in stored)
    assert stored[0]["hook_style"] != stored[1]["hook_style"]


def test_a_clear_winner_is_found_and_used_in_most_new_posts(client, session):
    pid = uuid.UUID(make_project(client))
    c = _campaign(session, pid)
    for _ in range(4):
        published(session, pid, c.id, "instagram", "question", "direct", 1000, 120)  # 12%
        published(session, pid, c.id, "instagram", "bold", "direct", 1000, 40)  # 4%
        published(session, pid, c.id, "instagram", "pain", "soft", 1000, 50)
    session.commit()
    rep = ex.report(session, pid)
    hook = rep["hook_style"]
    assert hook["winner"] == "question" and hook["winner_label"] == "سؤال مباشر"
    row = next(a for a in hook["arms"] if a["key"] == "question")
    assert row["n"] == 4 and row["lift"] > 0.5 and row["p_best"] >= 0.9
    assert rep["cta_style"]["winner"] is None or rep["cta_style"]["winner"] == "direct"
    plans = ex.assign(session, pid, 9, seed="s")
    counts = Counter(p["hook_style"] for p in plans)
    assert counts["question"] == 6 and len(counts) == 4  # two in three, the rest keep testing the others


def test_platform_differences_do_not_make_a_winner(client, session):
    """Style A only ran on the platform that always gets more engagement: relative to it, A is not better."""
    pid = uuid.UUID(make_project(client))
    c = _campaign(session, pid)
    for _ in range(4):
        published(session, pid, c.id, "facebook", "number", "direct", 1000, 150)
        published(session, pid, c.id, "facebook", "story", "direct", 1000, 150)
        published(session, pid, c.id, "instagram", "curiosity", "direct", 1000, 30)
    session.commit()
    rep = ex.report(session, pid)["hook_style"]
    lifts = {a["key"]: a["lift"] for a in rep["arms"] if a["n"]}
    assert all(abs(v) < 0.01 for v in lifts.values())  # each is exactly what its platform usually gets
    assert rep["winner"] is None


def test_too_few_results_name_no_winner(client, fake_llm, session):
    pid = uuid.UUID(make_project(client))
    c = _campaign(session, pid)
    published(session, pid, c.id, "instagram", "question", "direct", 1000, 300)
    published(session, pid, c.id, "instagram", "bold", "soft", 1000, 10)
    session.commit()
    r = client.get(f"/api/v1/projects/{pid}/experiments").json()
    assert r["hook_style"]["winner"] is None and r["hook_style"]["measured"] == 2
    assert all(a["p_best"] is None for a in r["hook_style"]["arms"])


def test_story_formats_that_work_come_first_and_others_keep_a_turn(client, session):
    from app.content.variety import pick_formats, proven_formats

    pid = uuid.UUID(make_project(client))
    c = _campaign(session, pid)
    for _ in range(3):
        published(session, pid, c.id, "instagram", "question", "direct", 1000, 140, story="customer_story")
        published(session, pid, c.id, "instagram", "question", "direct", 1000, 110, story="myth_fact")
        published(session, pid, c.id, "instagram", "question", "direct", 1000, 30, story="offer")
    session.commit()
    assert proven_formats(session, pid) == ["customer_story", "myth_fact"]  # best first; "offer" under the usual
    rep = ex.report(session, pid)["story_format"]
    assert next(a for a in rep["arms"] if a["key"] == "offer")["lift"] < 0
    picked = pick_formats(session, pid, 6, seed="s")
    assert picked[:2] == ["customer_story", "myth_fact"] and len(set(picked)) == 6  # still all different
    assert "offer" not in picked[:3]
