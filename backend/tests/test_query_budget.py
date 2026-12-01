"""The busiest pages ask the database a fixed number of questions, however many posts a project has.

Each page is loaded with a few posts and then with four times as many: the number of SQL statements may grow by
a small constant, never with the posts (an "N+1" loop turns a 30-post calendar on a phone into hundreds of queries
holding SQLite's lock). Response size is checked too, so a page never ships every post's full history.
"""
import uuid
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import event

from app.models import Campaign, ContentItem, PostMetric, Publication
from tests.test_api import make_project

PAGES = [
    "/api/v1/projects/{pid}/calendar?start={start}&end={end}",
    "/api/v1/projects/{pid}/publications",
    "/api/v1/projects/{pid}/campaigns/{cid}",
    "/api/v1/projects/{pid}/approvals",
    "/api/v1/projects/{pid}/voice",
    "/api/v1/projects/{pid}/voice/jobs",
    "/api/v1/projects/{pid}/autopilot",
    "/api/v1/dashboard",
    "/api/v1/projects/{pid}/results",
    "/api/v1/projects/{pid}/experiments",
]
SLACK = 6  # statements a page may add for more rows (e.g. one more batch), never one per post


@contextmanager
def counting(engine):
    seen: list[str] = []

    def before(conn, cursor, statement, params, context, executemany):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", before)


def add_posts(session, pid, cid, n, start):
    for i in range(n):
        it = ContentItem(project_id=pid, campaign_id=cid, type="social_post", platform="instagram",
                         day_offset=i % 7, planned_date=start + timedelta(days=i % 7), headline=f"منشور {i}",
                         caption="نص", cta="اطلب", media_type="video" if i % 2 else "image",
                         status=("pending_approval", "approved", "design_ready", "ai_generated")[i % 4],
                         design={"template_key": "offer_square", "video_scenes": [f"سطر {i}", "سطر مشترك"]})
        session.add(it)
        session.flush()
        if it.status == "approved":
            session.add(Publication(content_item_id=it.id, project_id=pid, platform="instagram", provider="manual",
                                    status="scheduled", scheduled_at=datetime.combine(start, time(10)), attempts=0))
            done = Publication(content_item_id=it.id, project_id=pid, platform="facebook", provider="manual",
                               status="published", scheduled_at=datetime.combine(start, time(9)),
                               published_at=datetime.combine(start, time(9)), attempts=0)
            session.add(done)
            session.flush()
            session.add(PostMetric(publication_id=done.id, project_id=pid, source="manual", reach=1000, likes=50 + i))
    session.commit()


def _most_repeated(statements: list[str]) -> str:
    import collections
    import re

    text, n = collections.Counter(re.sub(r"\s+", " ", x)[:160] for x in statements).most_common(1)[0]
    return f"{n}x {text}"


def measure(client, engine, pid, cid, start):
    out = {}
    for page in PAGES:
        url = page.format(pid=pid, cid=cid, start=start.isoformat(), end=(start + timedelta(days=6)).isoformat())
        with counting(engine) as seen:
            r = client.get(url)
        assert r.status_code == 200, (url, r.text[:200])
        out[page] = (len(seen), len(r.content), seen)
    return out


def test_pages_do_not_ask_once_per_post(client, fake_llm, session, engine):
    pid = uuid.UUID(make_project(client))
    client.put(f"/api/v1/projects/{pid}/brand", json={"name": "المذاق", "tone": "ودية", "language": "ar",
                                                      "video_voice": "clone"})
    camp = Campaign(project_id=pid, name="c", objective="o", brief="", strategy="s", duration_days=7,
                    start_date=date.today())
    session.add(camp)
    session.commit()
    start = date.today() + timedelta(days=1)
    add_posts(session, pid, camp.id, 4, start)
    small = measure(client, engine, pid, camp.id, start)
    add_posts(session, pid, camp.id, 12, start)
    large = measure(client, engine, pid, camp.id, start)
    grew = {page: (small[page][0], large[page][0], _most_repeated(large[page][2]))
            for page in PAGES if large[page][0] > small[page][0] + SLACK}
    assert not grew, f"queries grow with the number of posts (4 posts -> 16 posts): {grew}"
    for page in PAGES:  # 16 posts must stay a small page (no histories, no base64 images)
        assert large[page][1] < 200_000, (page, large[page][1])


@pytest.mark.parametrize("n", [1])
def test_counting_sees_queries(engine, session, n):
    with counting(engine) as seen:
        session.execute(__import__("sqlalchemy").text("SELECT 1"))
    assert len(seen) == n
