"""Autopilot: every coming day gets content, planned from results; the person only approves."""
import copy
import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.ai import worker as campaign_worker
from app.autopilot import planner, service
from app.designs import factory
from app.designs import worker as design_worker
from app.models import (AutopilotSettings, Campaign, CampaignJob, ContentItem, PerformanceAlert, PostMetric,
                        Project, Publication)
from tests.test_api import GOOD_ITEM, make_project
from tests.test_designs import StubProvider

RIYADH = ZoneInfo("Asia/Riyadh")


def today() -> date:
    return datetime.now(RIYADH).date()


def items_payload(n, templates=("offer_square",)):
    items = []
    for i in range(n):
        it = copy.deepcopy(GOOD_ITEM)
        it["day_offset"] = i
        it["headline"] = f"عنوان رقم {i}"
        it["design"]["template_key"] = templates[i % len(templates)]
        if it["design"]["template_key"] != "offer_square":
            it["design"]["fields"] = {"before": "قبل", "after": "بعد", "step_1": "أ", "step_2": "ب", "step_3": "ج",
                                      "description": "وصف"}
        items.append(it)
    return {"name": "حملة الطيار الآلي", "objective": "increase_orders", "strategy": "s", "content_items": items}


@pytest.fixture
def ap(client, engine, fake_llm, monkeypatch):
    """A project with the autopilot on: 1 post a day, 7 days ahead, Instagram + Facebook, no videos.
    Its accounts count as connected (the not-connected brake is tested in test_health)."""
    from app.insights import health
    monkeypatch.setattr(health, "_unconnected", lambda session, project_id: [])
    pid = make_project(client)
    r = client.put(f"/api/v1/projects/{pid}/autopilot", json={
        "enabled": True, "posts_per_day": 1, "platforms": ["instagram", "facebook"], "horizon_days": 7,
        "batch_days": 7, "videos_per_week": 0, "review_lead_days": 2})
    assert r.status_code == 200, r.text
    maker = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(campaign_worker, "SessionLocal", maker)
    monkeypatch.setattr(design_worker, "SessionLocal", maker)
    monkeypatch.setattr(campaign_worker, "get_provider", lambda: fake_llm)
    monkeypatch.setattr(factory, "get_design_provider", lambda session=None: StubProvider())
    monkeypatch.setattr(design_worker, "get_design_provider", lambda session=None: StubProvider())
    return pid, maker


def run_campaign_job(fake_llm, n):
    fake_llm.responses.append(items_payload(n))
    assert campaign_worker.process_one() is True


def drain_designs():
    while design_worker.process_one():
        pass


def test_settings_validation(client):
    pid = make_project(client)
    assert client.put(f"/api/v1/projects/{pid}/autopilot", json={"post_times": ["25:00"]}).status_code == 422
    body = client.put(f"/api/v1/projects/{pid}/autopilot", json={"post_times": ["9:5"], "platforms": ["instagram"]}).json()
    assert body["settings"]["post_times"] == ["09:05"]
    assert client.post(f"/api/v1/projects/{pid}/autopilot/run").status_code == 409  # not enabled


def test_full_loop_generate_design_submit_approve_schedule(client, ap, fake_llm):
    pid, maker = ap
    # 1) an empty week: the autopilot queues ONE campaign for the 6 missing days after today
    state = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()
    assert state["report"]["queued_campaign"]
    assert state["summary"]["missing_days"] == 7
    with maker() as s:
        job = s.scalar(select(CampaignJob))
        assert job.request["post_count"] == 6
        assert job.request["start_date"] == (today() + timedelta(days=1)).isoformat()
        assert "day_offset" in job.request["brief"]
    # a second check while it is generating does not queue another one
    assert client.post(f"/api/v1/projects/{pid}/autopilot/run").json()["report"]["queued_campaign"] is None

    # 2) the campaign worker generates it: posts land on the free days, at a time, on both platforms
    run_campaign_job(fake_llm, 6)
    with maker() as s:
        c = s.scalar(select(Campaign))
        assert c.source == "autopilot" and c.autopilot["angle"]
        items = sorted(c.items, key=lambda i: i.planned_date)
        assert [i.planned_date for i in items] == [today() + timedelta(days=k) for k in range(1, 7)]
        assert all(i.planned_time for i in items)
        assert all({v.platform for v in i.variants} == {"facebook"} for i in items)

    # 3) next check: designs are queued; once rendered, the check after sends them for approval and notifies
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    drain_designs()
    state = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()
    assert state["summary"]["pending_approval"] == 6
    with maker() as s:
        assert s.scalar(select(PerformanceAlert).where(PerformanceAlert.type == "approval_needed"))
        assert s.scalar(select(PerformanceAlert).where(PerformanceAlert.type == "schedule_gap"))  # tomorrow not approved

    # 4) the only human step: approve -> scheduled automatically on its day and time (both platforms)
    first = next(r for r in state["coverage"] if r["items"])["items"][0]
    assert client.post(f"/api/v1/content-items/{first['id']}/approve").json()["status"] == "approved"
    with maker() as s:
        pubs = s.scalars(select(Publication).where(Publication.content_item_id == uuid.UUID(first["id"]))).all()
        assert {p.platform for p in pubs} == {"instagram", "facebook"}
        local = pubs[0].scheduled_at.replace(tzinfo=UTC).astimezone(RIYADH)
        assert local.date() == today() + timedelta(days=1)
        assert local.strftime("%H:%M") == first["time"]


def test_rejected_post_is_replaced(client, ap, fake_llm):
    pid, maker = ap
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    run_campaign_job(fake_llm, 6)
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    drain_designs()
    state = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()
    rejected = next(r for r in state["coverage"] if r["items"])["items"][0]
    client.post(f"/api/v1/content-items/{rejected['id']}/reject", json={"reason": "لا يناسب"})
    state = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()
    assert state["report"]["queued_campaign"]  # the rejected day is a gap again
    with maker() as s:
        job = s.scalars(select(CampaignJob).order_by(CampaignJob.created_at.desc())).first()
        assert job.request["post_count"] == 1
        assert job.request["autopilot"]["slots"][0]["date"] == (today() + timedelta(days=1)).isoformat()


def test_unapproved_post_rolls_to_next_free_day(client, ap, fake_llm):
    pid, maker = ap
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    run_campaign_job(fake_llm, 6)
    with maker() as s:  # pretend the person did not approve day 1 in time: it is now yesterday's
        item = s.scalars(select(ContentItem).order_by(ContentItem.planned_date)).first()
        item.planned_date = today() - timedelta(days=1)
        last = s.scalars(select(ContentItem).order_by(ContentItem.planned_date.desc())).first()
        last.status = "archived"  # free a day at the end of the week
        s.commit()
        moved_id = item.id
    report = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()["report"]
    assert report["moved"] == 1
    with maker() as s:
        assert s.get(ContentItem, moved_id).planned_date == today() + timedelta(days=1)


def test_daily_cap_and_failure_backoff(client, ap, monkeypatch):
    pid, maker = ap
    with maker() as s:
        for k in range(service.MAX_JOBS_PER_DAY):
            s.add(CampaignJob(project_id=uuid.UUID(pid), idempotency_key=f"autopilot:x:{k}", request={},
                              status="completed"))
        s.commit()
    report = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()["report"]
    assert report["queued_campaign"] is None


def test_disabled_project_does_nothing(client, ap):
    pid, maker = ap
    client.put(f"/api/v1/projects/{pid}/autopilot", json={"enabled": False})
    with maker() as s:
        assert service.tick(s, uuid.UUID(pid))["enabled"] is False
        assert s.scalar(select(CampaignJob)) is None


# ---------------------------------------------------------------- learning (planner, no LLM)

def cfg(**kw):
    return AutopilotSettings(**({"post_times": [], "platforms": ["instagram"], "videos_per_week": 1, "guidance": ""} | kw))


def test_times_explore_then_exploit_best_hour():
    ins = planner.Insight()
    times, mode = planner.choose_times(cfg(), ins, 6)
    assert mode == "exploring" and set(times) == set(planner.DEFAULT_TIMES)
    ins.time_scores = {"13:00": (2.0, 5), "17:00": (6.0, 4), "20:00": (3.0, 3)}
    times, mode = planner.choose_times(cfg(), ins, 6)
    assert mode == "learned" and times.count("17:00") == 4 and len(set(times)) > 1  # still testing others
    assert planner.choose_times(cfg(post_times=["21:30"]), ins, 3) == (["21:30"] * 3, "fixed")


def test_video_share_follows_results():
    ins = planner.Insight(media_scores={"video": (6.0, 4), "image": (3.0, 5)})
    assert planner.choose_video_count(cfg(videos_per_week=1), ins, posts=7, days=7) == 2
    ins.media_scores = {"video": (1.0, 4), "image": (3.0, 5)}
    assert planner.choose_video_count(cfg(videos_per_week=1), ins, posts=7, days=7) == 0
    assert planner.choose_video_count(cfg(videos_per_week=0), planner.Insight(), posts=7, days=7) == 0


def test_reels_lead_when_images_reach_nobody():
    """Real case: images reached 0 people over many posts, reels reached 53-113: the batch becomes reels-led."""
    ins = planner.Insight(media_reach={"image": (0.0, 17), "video": (80.0, 15)})
    n, mode = planner.video_plan(cfg(videos_per_week=1), ins, posts=7, days=7)
    assert (n, mode) == (6, "learned_video_reach")  # one image a week keeps images measured
    ins.media_reach = {"image": (100.0, 5), "video": (110.0, 5)}
    assert planner.video_plan(cfg(videos_per_week=1), ins, posts=7, days=7)[0] == 1  # no clear lead: settings
    assert planner.video_plan(cfg(videos_per_week=1), planner.Insight(), posts=7, days=7) == (1, "settings")


def test_media_mix_setting_overrides_learning():
    ins = planner.Insight(media_reach={"image": (500.0, 9), "video": (10.0, 9)})  # even if images win
    assert planner.video_plan(cfg(media_mix="video_only"), ins, posts=7, days=7) == (7, "video_only")
    assert planner.video_plan(cfg(media_mix="video_first"), ins, posts=7, days=7) == (6, "video_first")
    assert planner.video_plan(cfg(media_mix="video_first"), ins, posts=14, days=14)[0] == 12
    assert planner.video_plan(cfg(media_mix="fixed", videos_per_week=2), ins, posts=7, days=7) == (2, "fixed")
    ins = planner.Insight(media_reach={"image": (0.0, 17), "video": (80.0, 15)})
    assert planner.video_plan(cfg(media_mix="fixed", videos_per_week=0), ins, posts=7, days=7)[0] == 0


def test_media_mix_saved_and_validated(client):
    pid = make_project(client)
    body = client.put(f"/api/v1/projects/{pid}/autopilot", json={"media_mix": "video_first"}).json()
    assert body["settings"]["media_mix"] == "video_first"
    assert client.put(f"/api/v1/projects/{pid}/autopilot", json={"media_mix": "images"}).status_code == 422


def test_brief_uses_best_templates_and_hooks():
    ins = planner.Insight(template_scores={"steps_square": (7.0, 3), "offer_square": (2.0, 4), "quote_square": (4.0, 3)},
                          top_headlines=["أفضل افتتاحية"], recent_headlines=["عنوان قديم"])
    start = date(2030, 1, 1)
    brief = planner.build_brief(planner.ANGLES[0], cfg(guidance="لا تذكر المنافسين"), ins,
                                [start, start + timedelta(days=2)], start)
    assert "steps_square" in brief.split("القوالب الأعلى")[1].split("\n")[0]
    assert "offer_square" in brief  # named as the weakest to use less
    assert "أفضل افتتاحية" in brief and "عنوان قديم" in brief and "لا تذكر المنافسين" in brief
    assert "0: 1، 2: 1" in brief


def test_angle_learns_from_measured_campaigns(client, ap, fake_llm):
    pid, maker = ap
    with maker() as s:
        p = uuid.UUID(pid)
        for angle in ("قصة العلامة", "خطوات", "عرض محدود"):  # the last one was "عرض محدود"
            s.add(Campaign(project_id=p, name=angle, objective="x", source="autopilot", autopilot={"angle": angle}))
            s.commit()
        ins = planner.Insight(angle_scores={"خطوات": (9.0, 4), "عرض محدود": (12.0, 5), "قصة العلامة": (1.0, 3)})
        angle, mode = planner.choose_angle(s, p, ins)
        assert (angle[0], mode) == ("خطوات", "exploit")  # best measured, but never the same as the last one
        s.add(Campaign(project_id=p, name="4", objective="x", source="autopilot", autopilot={"angle": "خطوات"}))
        s.add(Campaign(project_id=p, name="5", objective="x", source="autopilot", autopilot={"angle": "عرض محدود"}))
        s.commit()
        angle, mode = planner.choose_angle(s, p, ins)  # every third batch explores the least used angle
        assert mode == "explore" and angle[0] not in ("خطوات", "عرض محدود", "قصة العلامة")


def test_insight_reads_real_results(client, ap, fake_llm):
    pid, maker = ap
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    run_campaign_job(fake_llm, 6)
    with maker() as s:
        items = s.scalars(select(ContentItem)).all()
        for k, it in enumerate(items[:4]):
            pub = Publication(content_item_id=it.id, project_id=it.project_id, platform="instagram", provider="dryrun",
                              status="published", scheduled_at=datetime(2030, 1, 1, 14 if k % 2 else 17, tzinfo=UTC),
                              published_at=datetime.now(UTC))
            s.add(pub)
            s.flush()
            s.add(PostMetric(publication_id=pub.id, project_id=it.project_id, reach=100, likes=10 * (k + 1)))
        s.commit()
        project = s.get(Project, uuid.UUID(pid))
        ins = planner.insight(s, project, today())
    assert ins.measured == 4
    assert ins.top_headlines[0] == items[3].headline
    assert set(ins.time_scores) == {"20:00", "17:00"}  # 14:00 / 17:00 UTC in Riyadh time
    assert ins.angle_scores  # results are tied back to the autopilot campaign's angle
    assert ins.media_reach["image"] == (100.0, 4)


def test_preview_endpoint(client, ap):
    pid, _ = ap
    body = client.get(f"/api/v1/projects/{pid}/autopilot/preview").json()
    assert len(body["slots"]) == 6 and body["plan"]["request"]["post_count"] == 6


def test_approved_but_unscheduled_post_is_scheduled_on_the_next_check(client, ap, fake_llm):
    """Approval scheduling was refused (e.g. an expired account); once fixed, the next check schedules it."""
    pid, maker = ap
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    run_campaign_job(fake_llm, 6)
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    drain_designs()
    state = client.post(f"/api/v1/projects/{pid}/autopilot/run").json()
    iid = next(r for r in state["coverage"] if r["items"])["items"][0]["id"]
    client.post(f"/api/v1/content-items/{iid}/approve")
    with maker() as s:  # as if scheduling had been refused at approval time
        for p in s.scalars(select(Publication).where(Publication.content_item_id == uuid.UUID(iid))):
            s.delete(p)
        s.commit()
    client.post(f"/api/v1/projects/{pid}/autopilot/run")
    with maker() as s:
        pubs = s.scalars(select(Publication).where(Publication.content_item_id == uuid.UUID(iid))).all()
        assert {p.platform for p in pubs} == {"instagram", "facebook"}


def test_autopilot_never_reschedules_manually_cancelled_and_respects_brake(client, ap):
    """Live 2026-12-22: cancelling 23–31 Dec was undone by the next tick, past the 3/week brake."""
    from app.models import DesignAsset, DesignJob

    pid, maker = ap
    with maker() as s:
        project = s.get(Project, uuid.UUID(pid))
        campaign = Campaign(project_id=project.id, name="c", objective="x", source="autopilot")
        s.add(campaign)
        s.flush()
        items = []
        for k in range(1, 8):  # seven approved daily posts from tomorrow
            item = ContentItem(project_id=project.id, campaign_id=campaign.id, platform="instagram",
                               planned_date=today() + timedelta(days=k), planned_time="13:00",
                               headline=f"منشور {k}", caption="نص", status="approved")
            s.add(item)
            s.flush()
            job = DesignJob(content_item_id=item.id, provider="stub", idempotency_key=f"guard-{k}",
                            status="completed")
            s.add(job)
            s.flush()
            s.add(DesignAsset(content_item_id=item.id, job_id=job.id, provider="stub",
                              template_key="offer_square", storage_key=f"d/{k}.png", width=10, height=10))
            items.append(item)
        # the first was scheduled, then cancelled by hand: a decision, not a gap
        s.add(Publication(content_item_id=items[0].id, project_id=project.id, platform="instagram",
                          provider="meta", status="cancelled",
                          scheduled_at=datetime.now(UTC) + timedelta(days=1)))
        s.commit()
        cfg = planner.get_settings(s, project.id)
        cfg.health = {"max_per_week": 3}
        cfg.brake = "auto"
        s.commit()
        done = service._schedule_approved(s, project, cfg)
        pubs = s.scalars(select(Publication).where(Publication.project_id == project.id)).all()
        live = [p for p in pubs if p.status != "cancelled"]
        assert done == 3 and len(live) == 3  # brake cap for the week, not all seven
        assert all(p.content_item_id != items[0].id for p in live)  # cancelled one never recreated
        assert service._schedule_approved(s, project, cfg) == 0  # next tick: still nothing more
