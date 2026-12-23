"""Results measurement: 24h/7d snapshots, format medians, trial funnel, honest rates."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.insights import metrics
from app.models import Campaign, ContentItem, PostMetric, PostMetricSnapshot, Project, Publication, SocialComment

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def _pub(session, published_at, design=None, platform="instagram"):
    project = Project(name="معين")
    session.add(project)
    session.flush()
    campaign = Campaign(project_id=project.id, name="c", objective="engagement")
    session.add(campaign)
    session.flush()
    item = ContentItem(project_id=project.id, campaign_id=campaign.id, platform=platform,
                       headline="h", design=design or {}, media_type="video")
    session.add(item)
    session.flush()
    pub = Publication(content_item_id=item.id, project_id=project.id, platform=platform, provider=platform,
                      status="published", scheduled_at=published_at, published_at=published_at, external_id="X1")
    session.add(pub)
    session.commit()
    return project, pub


def test_snapshot_frozen_inside_window_and_never_backfilled(session):
    project, pub = _pub(session, NOW - timedelta(hours=30))
    row = PostMetric(publication_id=pub.id, project_id=project.id, views=100, reach=80, likes=2)
    session.add(row)
    session.flush()
    assert metrics.capture_snapshots(session, pub, row, now=NOW) == 1  # h24 only, d7 not due
    session.commit()
    snap = session.scalar(select(PostMetricSnapshot))
    assert snap.checkpoint == "h24" and snap.views == 100
    # a fetch 10 days after publishing must not invent h24/d7 from today's numbers
    project2, pub2 = _pub(session, NOW - timedelta(days=10))
    row2 = PostMetric(publication_id=pub2.id, project_id=project2.id, views=999, reach=900)
    session.add(row2)
    session.flush()
    assert metrics.capture_snapshots(session, pub2, row2, now=NOW) == 0


def test_rate_guard_kills_inflated_percentages():
    assert metrics.engagement_rate(1, 4) is None       # the old "25%" on 4 views
    assert metrics.engagement_rate(6, 1) is None       # the old "600%"
    assert metrics.engagement_rate(2, 0) is None
    assert metrics.engagement_rate(2, None) is None
    assert metrics.engagement_rate(5, 500) == 0.01


def test_funnel_counts_requests_codes_and_claims_not_downloads(session):
    project, _ = _pub(session, NOW)
    session.add_all([
        SocialComment(project_id=project.id, platform="facebook", external_id="1",
                      handled_by="rule:تجربة", trial_code="XXXX-XXXX"),
        SocialComment(project_id=project.id, platform="youtube", external_id="2",
                      handled_by="rule:تجربة", trial_code="YYYY-YYYY", claim_token_hash="h" * 64,
                      claimed_at=NOW),
        SocialComment(project_id=project.id, platform="youtube", external_id="3", handled_by="ai"),
    ])
    session.commit()
    f = metrics.funnel(session, project.id)
    assert f["trial_requests"] == 2 and f["codes_issued"] == 2
    assert f["claim_links_sent"] == 1 and f["claim_links_opened"] == 1
    assert f["downloads"] is None and f["activations"] is None  # unknown, never zero


def test_format_median_uses_d7_snapshots(session):
    project, pub = _pub(session, NOW - timedelta(days=8), design={"story_format": "story", "hook_style": "story"})
    for views in (10, 30, 200):
        session.add(PostMetricSnapshot(publication_id=uuid.uuid4(), project_id=project.id, checkpoint="d7",
                                       captured_at=NOW, views=views, reach=views, likes=1))
    session.commit()
    rows = metrics.project_results(session, project.id)
    # snapshots above belong to other publications; attach the real one and re-read
    session.add(PostMetricSnapshot(publication_id=pub.id, project_id=project.id, checkpoint="d7",
                                   captured_at=NOW, views=42, reach=40, likes=1))
    session.commit()
    rows = metrics.project_results(session, project.id)
    assert rows[0]["snapshots"]["d7"]["views"] == 42
    med = metrics.format_medians(rows)
    assert med["story_format"] == [{"key": "story", "n": 1, "median_views": 42, "median_reach": 40,
                                    "median_engagement": 1, "engagement_rate": 0.025}]
    assert metrics._median([10, 30, 200]) == 30


def test_summary_always_carries_funnel_and_medians_even_when_empty(session):
    """The results card renders from summary.funnel; it must exist (zeros/unknown)
    even before any trial comment or snapshot, never silently absent."""
    project, _ = _pub(session, NOW)
    summary = metrics.project_summary(session, project.id)
    assert summary["funnel"]["trial_requests"] == 0
    assert summary["funnel"]["downloads"] is None
    assert summary["medians"] == {"story_format": [], "hook_style": [], "cta_style": [], "platform": []}


def test_frontend_modules_revalidate_instead_of_heuristic_cache(client):
    """PR #90 deployed but browsers kept the old results.js: no Cache-Control meant
    heuristic caching. UI files must send no-cache so ETag revalidation happens."""
    for path in ("/ui/", "/ui/pages/results.js", "/ui/app.js"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers.get("cache-control") == "no-cache", path
    assert "قمع «تجربة» ووسيط الصيغ" in client.get("/ui/pages/results.js").text
    assert "بيانات القمع غير متاحة بعد" in client.get("/ui/pages/results.js").text
