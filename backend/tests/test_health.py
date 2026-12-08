"""The corrective loop: an absolute diagnosis of the results, the autopilot brake, corrective campaigns and the
weekly review."""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.ai.context import build_campaign_context
from app.autopilot import planner, service
from app.config import settings
from app.insights import health, review
from app.models import AutopilotSettings, CampaignJob, PerformanceAlert, PostMetric, Project, Publication, SocialConnection
from tests.test_autopilot import ap, items_payload  # noqa: F401  (fixture)
from tests.test_publishing import approved  # noqa: F401  (fixture)

PLATFORMS = ("instagram", "facebook", "linkedin", "tiktok", "x")
REVIEW = {"summary": "الوصول شبه معدوم", "root_cause": "المنشورات لا تظهر للناس", "content": ["ابدأ بسؤال"],
          "format": ["ريلز قصير"], "project": ["موّل أفضل منشور بمبلغ صغير"], "next_week": "3 منشورات بصيغ مختلفة"}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", "k" * 40)


REAL_UNCONNECTED = health._unconnected


@pytest.fixture(autouse=True)
def connected(monkeypatch):
    """Accounts count as connected unless a test puts the real check back."""
    monkeypatch.setattr(health, "_unconnected", lambda session, project_id: [])


def publish(session, pid, item_ids, metrics: list[dict | None], days_ago=1):
    """One published post per metrics entry (None = published without numbers)."""
    now = datetime.now(timezone.utc)
    combos = [(i, p) for p in PLATFORMS for i in item_ids]
    for (item_id, platform), m in zip(combos, metrics):
        pub = Publication(content_item_id=uuid.UUID(item_id), project_id=uuid.UUID(pid), platform=platform,
                          provider="manual", status="published", scheduled_at=now - timedelta(days=days_ago),
                          published_at=now - timedelta(days=days_ago), external_id=f"E{uuid.uuid4().hex[:6]}")
        session.add(pub)
        session.flush()
        if m is not None:
            session.add(PostMetric(publication_id=pub.id, project_id=uuid.UUID(pid), **m))
    session.commit()


def items(body):
    return [it["id"] for it in body["items"]]


# ---------------------------------------------------------------- diagnosis

def test_too_few_posts_is_still_learning(approved, session):  # noqa: F811
    pid, body = approved
    publish(session, pid, items(body), [{"reach": 3, "likes": 0}] * 4)
    assert health.diagnose(session, uuid.UUID(pid))["state"] == "learning"


def test_posts_nobody_sees_are_invisible_and_braked_to_one_a_week(approved, session):  # noqa: F811
    pid, body = approved
    publish(session, pid, items(body), [{"reach": 4, "likes": 0}] * 6)
    h = health.diagnose(session, uuid.UUID(pid))
    assert h["state"] == "invisible" and h["max_per_week"] == 1
    assert any("Live" in a for a in h["actions"])
    assert health.brake_cap(h, "auto") == 1 and health.brake_cap(h, "off") is None


def test_no_reach_and_no_interactions_is_unmeasured_and_paused(approved, session):  # noqa: F811
    pid, body = approved
    publish(session, pid, items(body), [{"likes": 0}] * 4 + [None] * 2)
    h = health.diagnose(session, uuid.UUID(pid))
    assert h["state"] == "unmeasured" and h["max_per_week"] == 1
    assert any("read_insights" in a for a in h["actions"])


def test_no_reach_but_real_interactions_is_unmeasured_without_brake(approved, session):  # noqa: F811
    pid, body = approved
    publish(session, pid, items(body), [{"likes": 12, "comments": 3}] * 6)
    h = health.diagnose(session, uuid.UUID(pid))
    assert h["state"] == "unmeasured" and h["max_per_week"] is None


def test_small_page_is_low_reach_and_says_content_alone_will_not_fix_it(approved, session):  # noqa: F811
    pid, body = approved
    session.add(SocialConnection(project_id=uuid.UUID(pid), platform="facebook", account_id="P", token_enc="x",
                                 followers=120))
    publish(session, pid, items(body), [{"reach": 60, "likes": 3}] * 6)
    h = health.diagnose(session, uuid.UUID(pid))
    assert h["state"] == "low_reach" and h["small_audience"] and h["max_per_week"] == 3
    assert any("موّل" in a for a in h["actions"]) and "120" in h["reason"]


def test_seen_but_ignored_is_low_engagement_and_healthy_otherwise(approved, session):  # noqa: F811
    pid, body = approved
    publish(session, pid, items(body), [{"reach": 1000, "likes": 2}] * 6)
    assert health.diagnose(session, uuid.UUID(pid))["state"] == "low_engagement"
    for m in session.query(PostMetric).all():
        m.likes = 60
    session.commit()
    h = health.diagnose(session, uuid.UUID(pid))
    assert h["state"] == "healthy" and h["max_per_week"] is None


def test_old_posts_do_not_count(approved, session):  # noqa: F811
    pid, body = approved
    publish(session, pid, items(body), [{"reach": 2}] * 6, days_ago=health.WINDOW_DAYS + 3)
    assert health.diagnose(session, uuid.UUID(pid))["posts"] == 0


def test_no_connected_account_stops_generation_whatever_the_results(client, ap, session, monkeypatch):  # noqa: F811
    pid, _ = ap
    monkeypatch.setattr(health, "_unconnected", REAL_UNCONNECTED)
    h = health.diagnose(session, uuid.UUID(pid))
    assert h["state"] == "not_connected" and h["max_per_week"] == 0
    assert set(h["unconnected"]) == {"instagram", "facebook"} and any("ربط" in a for a in h["actions"])

    state = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()
    assert state["report"]["health"] == "not_connected" and state["report"]["queued_campaign"] is None
    assert session.query(CampaignJob).count() == 0  # nothing generated that could never be published
    assert all(r["state"] == "rest" for r in state["coverage"][1:])
    assert "التوليد متوقف" in state["settings"]["last_status"]
    alert = session.query(PerformanceAlert).filter(PerformanceAlert.type == "performance_health").one()
    assert "متوقف" in alert.title

    session.add(SocialConnection(project_id=uuid.UUID(pid), platform="facebook", account_id="P", token_enc="x"))
    session.commit()
    assert health.diagnose(session, uuid.UUID(pid))["state"] == "learning"
    session.query(SocialConnection).update({"status": "expired"})
    session.commit()
    assert health.diagnose(session, uuid.UUID(pid))["state"] == "not_connected"  # an expired account publishes nothing


def test_only_manual_platforms_are_not_flagged(client, ap, session, monkeypatch):  # noqa: F811
    pid, _ = ap
    monkeypatch.setattr(health, "_unconnected", REAL_UNCONNECTED)
    session.query(AutopilotSettings).update({"platforms": ["tiktok"]})
    session.commit()
    assert health.diagnose(session, uuid.UUID(pid))["state"] == "learning"


# ---------------------------------------------------------------- the brake on the calendar

def test_rest_days_spread_the_capped_posts_over_each_week():
    today = date(2030, 1, 1)
    cov = [{"date": (today + timedelta(days=k)).isoformat(), "total": 0, "state": "missing", "at_risk": k < 3}
           for k in range(15)]
    planner.apply_brake(cov, today, 3)
    open_days = [r["date"] for r in cov[1:] if r["state"] != "rest"]
    assert len(open_days) == 6  # 3 in each of the two full weeks after today
    assert all(not r["at_risk"] for r in cov if r["state"] == "rest")
    assert planner.rest_days(cov, today, None) == set()
    assert len(planner.rest_days(cov, today, 0)) == 14  # nothing can be published: every coming day rests


def test_a_week_with_content_already_gets_no_more_while_braked():
    today = date(2030, 1, 1)
    cov = [{"date": (today + timedelta(days=k)).isoformat(), "total": 1 if k in (1, 2, 3) else 0,
            "state": "missing", "at_risk": False} for k in range(8)]
    planner.apply_brake(cov, today, 3)
    assert [r["state"] for r in cov[4:8]] == ["rest"] * 4


def test_braked_autopilot_queues_a_small_corrective_campaign_and_alerts_once(client, ap, session, fake_llm):  # noqa: F811
    pid, _ = ap
    # earlier content that nobody saw
    fake_llm.responses.append(items_payload(2))
    from tests.test_api import REQ
    body = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 2, "start_date": "2020-01-01"}).json()
    publish(session, pid, items(body), [{"reach": 2, "likes": 0}] * 6)
    fake_llm.responses.append({"summary": "ضعيف", "do": [], "avoid": [], "winning_hooks": []})  # lessons first
    fake_llm.responses.append(REVIEW)  # then the weekly review, in the same check

    state = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()
    assert state["report"]["health"] == "invisible"
    assert state["summary"]["rest_days"] > 0
    job = session.query(CampaignJob).filter(CampaignJob.idempotency_key.like("autopilot:%")).one()
    assert job.request["post_count"] <= 2  # one post a week over the horizon instead of one a day
    assert job.request["objective"] == "engagement" and "حملة تصحيحية" in job.request["brief"]
    assert job.request["autopilot"]["corrective"] is True
    assert "النشر مخفّض" in state["settings"]["last_status"]
    kinds = [a.type for a in session.query(PerformanceAlert).filter(PerformanceAlert.project_id == uuid.UUID(pid))]
    assert kinds.count("performance_health") == 1 and kinds.count("weekly_review") == 1

    client.post(f"/api/v1/projects/{pid}/autopilot/run")  # same diagnosis, same week: nothing new
    kinds = [a.type for a in session.query(PerformanceAlert).filter(PerformanceAlert.project_id == uuid.UUID(pid))]
    assert kinds.count("performance_health") == 1 and kinds.count("weekly_review") == 1

    # the owner turns the brake off: the full cadence again
    s = client.get(f"/api/v1/projects/{pid}/autopilot").json()["settings"]
    s["brake"] = "off"
    state = client.put(f"/api/v1/projects/{pid}/autopilot", json=s).json()
    assert state["summary"]["rest_days"] == 0


def test_poor_results_reach_every_campaign_prompt(approved, session):  # noqa: F811
    pid, body = approved
    project = session.get(Project, uuid.UUID(pid))
    assert "performance_status" not in build_campaign_context(session, project, "x").stable
    session.add(AutopilotSettings(project_id=project.id, health={"state": "low_engagement", "reason": "تفاعل 0.2%"}))
    session.commit()
    assert "تفاعل 0.2%" in build_campaign_context(session, project, "x").stable


# ---------------------------------------------------------------- health endpoint and the weekly review

def test_health_endpoint_and_review_on_demand(client, approved, session, fake_llm):  # noqa: F811
    pid, body = approved
    d = client.get(f"/api/v1/projects/{pid}/health").json()
    assert d["health"]["state"] == "learning" and d["review"] is None
    publish(session, pid, items(body), [{"reach": 1000, "likes": 1}] * 6)
    fake_llm.responses.append(REVIEW)
    r = client.post(f"/api/v1/projects/{pid}/review").json()
    assert r["root_cause"] == REVIEW["root_cause"] and r["project"] == REVIEW["project"]
    assert r["health"]["state"] == "low_engagement"
    assert "<review>" in fake_llm.calls[-1].user_message and "low_engagement" in fake_llm.calls[-1].user_message
    fake_llm.responses.append(REVIEW | {"summary": "تحديث"})
    client.post(f"/api/v1/projects/{pid}/review")  # the same week: replaced, not duplicated
    assert session.query(PerformanceAlert).filter(PerformanceAlert.type == review.TYPE).count() == 1
    assert client.get(f"/api/v1/projects/{pid}/health").json()["review"]["summary"] == "تحديث"
