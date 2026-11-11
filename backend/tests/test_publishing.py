import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.models import Publication
from app.publishing import service, worker
from app.social import provider as social
from app.storage.local import LocalStorage
from tests.test_api import REQ, campaign_payload, make_project
from tests.test_designs import StubProvider
from app.designs.service import DesignService

UTC = timezone.utc


@pytest.fixture
def approved(client, fake_llm, session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "auto_schedule_on_approval", False)
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=2))
    body = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 2, "start_date": "2030-11-02"}).json()
    storage = LocalStorage(str(tmp_path))
    for it in body["items"]:
        DesignService(session, StubProvider(), storage).generate(uuid.UUID(it["id"]))
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/approve-all")
    return pid, body


def test_only_approved_content_can_be_scheduled(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    body = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()
    r = client.post(f"/api/v1/content-items/{body['items'][0]['id']}/schedule", json={})
    assert r.status_code == 409


def test_schedule_all_uses_project_timezone(client, approved):
    pid, body = approved
    r = client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={"time": "19:00"}).json()
    assert r["scheduled"] == 2
    pubs = client.get(f"/api/v1/projects/{pid}/publications").json()
    # Asia/Riyadh is UTC+3, so 19:00 local = 16:00 UTC
    assert pubs[0]["scheduled_at"].startswith("2030-11-02T16:00:00")
    assert {p["status"] for p in pubs} == {"scheduled"}
    # scheduling twice is refused per item/platform
    again = client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={}).json()
    assert again["scheduled"] == 0 and len(again["skipped"]) == 2


def test_manual_provider_queues_for_hand_posting_then_mark_published(client, approved, engine, monkeypatch):
    pid, body = approved
    monkeypatch.setattr(settings, "publish_provider", "manual")
    iid = body["items"][0]["id"]
    client.post(f"/api/v1/content-items/{iid}/schedule", json={"scheduled_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()})
    maker = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(worker, "SessionLocal", maker)
    assert worker.process_due() == 1
    pub = client.get(f"/api/v1/projects/{pid}/publications").json()[0]
    assert pub["status"] == "awaiting_manual"
    r = client.post(f"/api/v1/publications/{pub['id']}/mark-published", json={"url": "https://x.com/post/1"}).json()
    assert r["status"] == "published" and r["external_url"] == "https://x.com/post/1"
    assert client.post(f"/api/v1/publications/{pub['id']}/cancel").status_code == 409


def test_dryrun_provider_publishes_and_future_items_wait(client, approved, engine, monkeypatch):
    pid, body = approved
    monkeypatch.setattr(settings, "publish_provider", "dryrun")
    now = datetime.now(UTC)
    client.post(f"/api/v1/content-items/{body['items'][0]['id']}/schedule", json={"scheduled_at": (now - timedelta(minutes=1)).isoformat()})
    client.post(f"/api/v1/content-items/{body['items'][1]['id']}/schedule", json={"scheduled_at": (now + timedelta(days=1)).isoformat()})
    monkeypatch.setattr(worker, "SessionLocal", sessionmaker(engine, expire_on_commit=False))
    assert worker.process_due() == 1 and worker.process_due() == 0
    statuses = sorted(p["status"] for p in client.get(f"/api/v1/projects/{pid}/publications").json())
    assert statuses == ["published", "scheduled"]


def test_failure_retries_with_backoff_then_fails(client, approved, engine, monkeypatch):
    pid, body = approved

    class Boom:
        name = "boom"

        def publish(self, payload):
            raise RuntimeError("api down")

    monkeypatch.setattr(service, "get_social_provider", lambda *a, **k: Boom())
    monkeypatch.setattr(settings, "publish_max_attempts", 2)
    client.post(f"/api/v1/content-items/{body['items'][0]['id']}/schedule", json={"scheduled_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()})
    maker = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(worker, "SessionLocal", maker)
    worker.process_due()
    with maker() as s:
        p = s.query(Publication).one()
        assert p.status == "scheduled" and p.attempts == 1 and p.last_error == "api down"
        assert p.scheduled_at.replace(tzinfo=UTC) > datetime.now(UTC) + timedelta(minutes=4)  # backoff
        p.scheduled_at = datetime.now(UTC) - timedelta(seconds=1)
        s.commit()
    worker.process_due()
    pub = client.get(f"/api/v1/projects/{pid}/publications").json()[0]
    assert pub["status"] == "failed"
    assert client.post(f"/api/v1/publications/{pub['id']}/retry").json()["status"] == "scheduled"


def test_claim_is_exclusive_and_crash_recovery(client, approved, engine, monkeypatch):
    pid, body = approved
    client.post(f"/api/v1/content-items/{body['items'][0]['id']}/schedule", json={"scheduled_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()})
    maker = sessionmaker(engine, expire_on_commit=False)
    with maker() as s1, maker() as s2:
        first = service.claim_due(s1)
        assert first is not None and service.claim_due(s2) is None  # second worker gets nothing
        assert service.recover_stuck(s2) == 1  # simulated crash: manual platform check required
        assert service.claim_due(s2) is None
        stuck = s2.get(Publication, first)
        assert stuck.status == "needs_check"
        service.confirm_retry(stuck)
        s2.commit()
        assert service.claim_due(s2) == first


def test_needs_check_requires_explicit_action(client, approved, engine):
    pid, body = approved
    pub = client.post(f"/api/v1/content-items/{body['items'][0]['id']}/schedule", json={"scheduled_at": "2030-01-01T10:00:00+00:00"}).json()
    maker = sessionmaker(engine, expire_on_commit=False)
    with maker() as session:
        current = session.get(Publication, uuid.UUID(pub["id"]))
        current.status = "needs_check"
        session.commit()
    assert client.post(f"/api/v1/publications/{pub['id']}/mark-published", json={"url": "https://example.test/already"}).json()["status"] == "published"

    pub2 = client.post(f"/api/v1/content-items/{body['items'][1]['id']}/schedule", json={"scheduled_at": "2030-01-01T10:00:00+00:00"}).json()
    with maker() as session:
        current = session.get(Publication, uuid.UUID(pub2["id"]))
        current.status = "needs_check"
        session.commit()
    assert client.post(f"/api/v1/publications/{pub2['id']}/confirm-retry").json()["status"] == "scheduled"


def test_cancel_and_reschedule(client, approved):
    pid, body = approved
    iid = body["items"][0]["id"]
    pub = client.post(f"/api/v1/content-items/{iid}/schedule", json={"scheduled_at": "2030-01-01T10:00:00+00:00"}).json()
    r = client.post(f"/api/v1/publications/{pub['id']}/reschedule", json={"scheduled_at": "2030-01-02T10:00:00+00:00"}).json()
    assert r["scheduled_at"].startswith("2030-01-02")
    assert client.post(f"/api/v1/publications/{pub['id']}/cancel").json()["status"] == "cancelled"
    # after cancelling, the item can be scheduled again
    assert client.post(f"/api/v1/content-items/{iid}/schedule", json={"scheduled_at": "2030-01-03T10:00:00+00:00"}).status_code == 201


def test_hand_posting_downloads_the_platform_layout_not_the_base_design():
    """LinkedIn by hand gets the 1200x1200 layout drawn for it (the one automatic publishing sends);
    Instagram/Facebook the 4:5 feed one; without a platform layout, the base design."""
    import uuid as _uuid

    from app.api.publishing_routes import _image
    from app.models import ContentItem

    item = ContentItem(id=_uuid.uuid4(), design={"platform_assets": {
        "linkedin": {"storage_key": "k1", "width": 1200, "height": 1200},
        "instagram_feed": {"storage_key": "k2", "width": 1080, "height": 1350}}})
    li = _image(item, "linkedin")
    assert li["url"].endswith("/design/image?platform=linkedin") and (li["width"], li["height"]) == (1200, 1200)
    assert _image(item, "facebook")["url"].endswith("?platform=instagram_feed")
    assert _image(item, "x") == {"url": f"/api/v1/content-items/{item.id}/design/image", "width": None, "height": None}


def test_publication_list_filters_by_period_and_loads_in_bulk(client, approved, engine):
    from sqlalchemy import event

    pid, body = approved
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={"time": "19:00"})
    statements = []
    event.listen(engine, "before_cursor_execute", lambda *a: statements.append(a[2]))
    everything = client.get(f"/api/v1/projects/{pid}/publications").json()
    item_selects = [s for s in statements if s.lstrip().upper().startswith("SELECT") and "FROM content_items" in s]
    assert len(everything) == 2 and len(item_selects) == 1  # one bulk load, not one query per publication
    assert client.get(f"/api/v1/projects/{pid}/publications?since=2031-01-01T00:00:00Z").json() == []
    assert len(client.get(f"/api/v1/projects/{pid}/publications?until=2031-01-01T00:00:00Z&limit=1").json()) == 1
