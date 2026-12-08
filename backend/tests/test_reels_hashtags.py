"""Reels first when short videos reach more people than images, and hashtags on every post."""
import copy
import uuid
from datetime import date

import pytest

from app.ai.orchestrator import clean_hashtags
from app.autopilot import planner
from app.config import settings
from app.models import AutopilotSettings, ContentItem, Project
from app.publishing.service import caption_for
from tests.test_api import GOOD_ITEM, REQ, make_project
from tests.test_health import publish  # noqa: F401
from tests.test_publishing import approved  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", "k" * 40)


def cfg(mode="auto", videos=1):
    return AutopilotSettings(format_mode=mode, videos_per_week=videos, post_times=[])


def test_reels_first_needs_clearly_more_reach_from_videos():
    ins = planner.Insight(media_reach={"video": (60.0, 4), "image": (0.0, 5)})
    assert planner.reels_first(cfg(), ins) == "learned"
    assert planner.choose_video_count(cfg(), ins, posts=3, days=7) == 3  # every post a reel
    assert planner.reels_first(cfg(), planner.Insight(media_reach={"video": (60.0, 2), "image": (0.0, 5)})) is None
    assert planner.reels_first(cfg(), planner.Insight(media_reach={"video": (5.0, 4), "image": (0.0, 5)})) is None
    assert planner.reels_first(cfg(), planner.Insight(media_reach={"video": (60.0, 4), "image": (40.0, 5)})) is None
    assert planner.reels_first(cfg("mixed"), ins) is None
    assert planner.reels_first(cfg("reels"), planner.Insight()) == "fixed"
    assert planner.choose_video_count(cfg("mixed"), ins, posts=3, days=7) == 1


def test_posts_nobody_saw_count_in_the_reach_by_format(approved, session):  # noqa: F811
    pid, body = approved
    ids = [it["id"] for it in body["items"]]
    session.query(ContentItem).filter(ContentItem.id == uuid.UUID(ids[0])).update({"media_type": "video"})
    session.commit()
    # item 0 (video) and item 1 (image) alternate across five platforms
    publish(session, pid, ids, [{"reach": 80}, {"reach": 0}] * 3 + [{"views": 40}, {"reach": 0}])
    ins = planner.insight(session, session.get(Project, uuid.UUID(pid)), date.today())
    assert ins.media_reach["video"] == (70.0, 4) and ins.media_reach["image"] == (0.0, 4)
    assert planner.reels_first(cfg(), ins) == "learned"


def test_hashtags_are_cleaned_stored_and_appended_when_publishing(client, fake_llm, session):
    pid = make_project(client)
    item = copy.deepcopy(GOOD_ITEM) | {"hashtags": ["تدريب الموظفين", "#الرياض", "#riyadh", "#Riyadh", "#a,b"]}
    fake_llm.responses.append({"name": "ح", "objective": "o", "strategy": "s", "content_items": [item]})
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    assert r.status_code < 300, r.text
    body = r.json()
    row = session.get(ContentItem, uuid.UUID(body["items"][0]["id"]))
    assert row.design["hashtags"] == ["#تدريب_الموظفين", "#الرياض", "#riyadh", "#ab"]
    assert caption_for(row, "instagram") == "تعالوا مع العائلة\n\n#تدريب_الموظفين #الرياض #riyadh #ab"
    row.caption = "x" * 270  # X allows 280: only what fits
    assert caption_for(row, "x") == row.caption
    row.design = {**row.design, "hashtags": []}
    assert caption_for(row, "instagram") == row.caption


def test_clean_hashtags_limits_and_dedupes():
    assert clean_hashtags([f"#t{i}" for i in range(9)]) == [f"#t{i}" for i in range(5)]
    assert clean_hashtags(None) == [] and clean_hashtags(["#", " ", "#" + "a" * 50]) == []


def test_format_mode_is_a_setting(client):
    pid = make_project(client)
    s = client.put(f"/api/v1/projects/{pid}/autopilot", json={"format_mode": "reels"}).json()["settings"]
    assert s["format_mode"] == "reels"
    assert client.put(f"/api/v1/projects/{pid}/autopilot", json={"format_mode": "x"}).status_code == 422
