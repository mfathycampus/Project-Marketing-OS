"""Reach by format counts posts nobody saw, and hashtags on every post."""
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
    return AutopilotSettings(media_mix=mode, videos_per_week=videos, post_times=[])


def test_posts_nobody_saw_count_in_the_reach_by_format(approved, session):  # noqa: F811
    pid, body = approved
    ids = [it["id"] for it in body["items"]]
    session.query(ContentItem).filter(ContentItem.id == uuid.UUID(ids[0])).update({"media_type": "video"})
    session.commit()
    # item 0 (video) and item 1 (image) alternate across five platforms
    publish(session, pid, ids, [{"reach": 80}, {"reach": 0}] * 3 + [{"views": 40}, {"reach": 0}])
    ins = planner.insight(session, session.get(Project, uuid.UUID(pid)), date.today())
    assert ins.media_reach["video"] == (70.0, 4) and ins.media_reach["image"] == (0.0, 4)
    assert planner.video_plan(cfg(), ins, posts=7, days=7) == (6, "learned_video_reach")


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
