"""Pre-flight before scheduling, warnings before the due time, daily account health."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import settings
from app.designs.canva.crypto import encrypt
from app.models import ContentItem, PerformanceAlert, Publication, SocialConnection
from app.publishing import monitor, preflight
from app.social.meta import MetaError
from tests.test_api import REQ, campaign_payload, make_project
from tests.test_publishing import approved  # noqa: F401 - fixture

UTC = timezone.utc


@pytest.fixture(autouse=True)
def encryption_key(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())


def connect(session, pid, platform, expires=None, status="active"):
    c = SocialConnection(project_id=uuid.UUID(pid), platform=platform, account_id="1", account_name="معين",
                         token_enc=encrypt("tok"), status=status, expires_at=expires)
    session.add(c)
    session.commit()
    return c


def test_no_design_is_refused_with_a_reason(client, fake_llm, session):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    item_id = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    item = session.get(ContentItem, uuid.UUID(item_id))
    res = preflight.check(session, item, "instagram")
    assert not res["ok"] and "تصميم" in res["errors"][0]


def test_unconnected_platform_goes_manual_with_a_warning(client, approved, session):  # noqa: F811
    pid, body = approved
    checks = client.get(f"/api/v1/content-items/{body['items'][0]['id']}/preflight").json()
    ig = checks[0]
    assert ig["ok"] and ig["mode"] == "manual" and "غير مربوط" in ig["warnings"][0]


def test_linkedin_token_expiring_before_the_post_blocks_scheduling(client, approved, session):  # noqa: F811
    pid, body = approved
    connect(session, pid, "linkedin", expires=datetime(2030, 11, 1, tzinfo=UTC))  # the post is on 2030-11-02
    iid = body["items"][0]["id"]
    client.post(f"/api/v1/content-items/{iid}/variants", json={"platforms": ["linkedin"], "use_ai": False})
    r = client.post(f"/api/v1/content-items/{iid}/schedule", json={"platform": "linkedin",
                                                                   "scheduled_at": "2030-11-02T16:00:00Z"})
    assert r.status_code == 409 and "ينتهي ربط لينكدإن" in r.json()["detail"]


def test_instagram_without_a_public_image_route_is_an_error(client, approved, session, monkeypatch):  # noqa: F811
    pid, body = approved
    monkeypatch.setattr(settings, "public_base_url", "")
    connect(session, pid, "instagram")
    item = session.get(ContentItem, uuid.UUID(body["items"][0]["id"]))
    res = preflight.check(session, item, "instagram")
    assert not res["ok"] and "رابطًا عامًا" in res["errors"][0]
    connect(session, pid, "facebook")  # the linked Facebook page hosts the picture
    assert preflight.check(session, item, "instagram")["ok"]


def test_caption_too_long_for_the_platform(client, approved, session):  # noqa: F811
    _, body = approved
    item = session.get(ContentItem, uuid.UUID(body["items"][0]["id"]))
    item.caption = "ا" * 300
    session.commit()
    assert "أطول من الحد" in preflight.check(session, item, "x")["errors"][0]


def test_due_soon_warns_once_when_a_post_would_fail(client, approved, session):  # noqa: F811
    pid, body = approved
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={})
    pub = session.scalars(select(Publication)).first()
    pub.scheduled_at = datetime.now(UTC) + timedelta(minutes=30)
    item = session.get(ContentItem, pub.content_item_id)
    item.caption = "ا" * 3000  # now too long for Instagram
    session.commit()
    assert monitor.check_due_soon(session) == 1
    assert monitor.check_due_soon(session) == 0  # once
    alert = session.scalar(select(PerformanceAlert).where(PerformanceAlert.type == "publish_risk"))
    assert "سيفشل" in alert.title and "أطول من الحد" in alert.reason


def test_publications_carry_their_checks(client, approved):  # noqa: F811
    pid, body = approved
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={})
    pubs = client.get(f"/api/v1/projects/{pid}/publications").json()
    assert pubs and pubs[0]["checks"]["mode"] == "manual"
    assert client.get(f"/api/v1/publications/{pubs[0]['id']}/attempts").json() == []


class FakeMeta:
    def __init__(self, fail_code=None):
        self.fail_code = fail_code

    def check_token(self, token):
        if self.fail_code:
            raise MetaError("Error validating access token", self.fail_code)


def test_account_health(client, session):
    pid = make_project(client)
    now = datetime(2030, 1, 1, tzinfo=UTC)
    li = connect(session, pid, "linkedin", expires=now + timedelta(days=3))
    fb = connect(session, pid, "facebook")
    out = monitor.check_accounts(session, FakeMeta(), now=now)
    assert out == {"checked": 2, "expired": 0, "expiring": 1}
    assert session.scalar(select(PerformanceAlert).where(PerformanceAlert.type == "account_expiring"))
    # Meta refuses the token (password changed): marked expired, alerted
    out = monitor.check_accounts(session, FakeMeta(fail_code=190), now=now)
    session.refresh(fb)
    assert fb.status == "expired" and out["expired"] == 1
    # LinkedIn's date passes
    monitor.check_accounts(session, FakeMeta(), now=now + timedelta(days=4))
    session.refresh(li)
    assert li.status == "expired"
    assert session.scalar(select(PerformanceAlert).where(PerformanceAlert.type == "account_expired"))
