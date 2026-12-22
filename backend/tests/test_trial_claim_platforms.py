"""«تجربة» on YouTube/TikTok (LinkedIn permanently excluded): public reply carries a one-time claim link, never the code.
Facebook/Instagram keep the private-message path (test_comments.py). Mocked HTTP only — live
platform behaviour is NOT proven by these tests."""
import re
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import claim_codes, comments as svc
from app.designs.canva.crypto import encrypt
from app.models import CommentRule, Publication, SocialComment, SocialConnection
from app.social.platform_comments import PlatformCommentsClient
from tests.test_api import REQ, campaign_payload, make_project

NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def key(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "encryption_key", "k" * 40)
    monkeypatch.setattr(settings, "claim_base_url", "https://marketing.getmaeen.com")


class FakePlatform:
    def __init__(self, rows=None):
        self.rows = rows or {}
        self.replies = []

    def comments(self, platform, object_id, token, account_id="", limit=50):
        return self.rows.get(object_id, [])

    def reply_comment(self, platform, comment_id, token, text, account_id="", object_id=""):
        self.replies.append((platform, comment_id, text))
        return f"R-{comment_id}"


def _code_http():
    def handler(request):
        return httpx.Response(200, json={"codes": ["FREE-TEST-CODE-1"]})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _setup(client, session, fake_llm, platform):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    p = uuid.UUID(pid)
    session.add(SocialConnection(project_id=p, platform=platform, account_id="ACC1",
                                 account_name="maeen_app", token_enc=encrypt("T")))
    pub = Publication(content_item_id=uuid.UUID(iid), project_id=p, platform=platform, provider="manual",
                      status="published", scheduled_at=NOW, published_at=NOW - timedelta(days=1),
                      external_id="VID1")
    session.add(pub)
    session.add(CommentRule(project_id=p, keyword="تجربة",
                            message="كودك: {code} حمّل من https://getmaeen.com/",
                            public_reply="بعتنالك رسالة خاصة 📩",
                            code_server="https://license.getmaeen.com", code_key_enc=encrypt("K")))
    session.commit()
    return pid, pub


def test_claim_link_redeems_once_and_expires(client, session, fake_llm):
    pid, pub = _setup(client, session, fake_llm, "youtube")
    c = SocialComment(project_id=uuid.UUID(pid), publication_id=pub.id, platform="youtube",
                      external_id="C9", author_id="u9", author_name="omar", text="تجربة",
                      commented_at=NOW, trial_code="FREE-TEST-CODE-1", code_issued_at=NOW)
    session.add(c)
    session.commit()
    url = claim_codes.make_claim(session, c, NOW)
    token = url.rsplit("/", 1)[-1]
    assert claim_codes.peek(session, token, NOW) is not None
    page = client.get(f"/claim/{token}")
    assert page.status_code == 200 and "FREE-TEST-CODE-1" not in page.text  # GET must not burn/show it
    shown = client.post(f"/claim/{token}")
    assert shown.status_code == 200 and "FREE-TEST-CODE-1" in shown.text
    assert client.post(f"/claim/{token}").status_code == 410  # once only
    assert client.get(f"/claim/{token}").status_code == 410
    # expired link
    c2 = SocialComment(project_id=uuid.UUID(pid), publication_id=pub.id, platform="tiktok",
                       external_id="C10", author_id="u10", author_name="mona", text="تجربة",
                       commented_at=NOW, trial_code="FREE-TEST-CODE-2", code_issued_at=NOW)
    session.add(c2)
    session.commit()
    token2 = claim_codes.make_claim(session, c2, NOW - timedelta(hours=100)).rsplit("/", 1)[-1]
    assert claim_codes.redeem(session, token2, NOW) is None


@pytest.mark.parametrize("platform", ["youtube", "tiktok"])
def test_apply_claim_rule_posts_link_and_dedupes(client, session, fake_llm, platform):
    pid, pub = _setup(client, session, fake_llm, platform)
    fake = FakePlatform()
    rows = []
    for cid in ("C1", "C2"):
        c = SocialComment(project_id=uuid.UUID(pid), publication_id=pub.id, platform=platform,
                          external_id=cid, author_id="u1", author_name="sara", text="تجربة",
                          commented_at=NOW)
        session.add(c)
        rows.append(c)
    session.commit()
    assert svc.apply_rules(session, rows[0], fake, NOW, code_http=_code_http())
    assert svc.apply_rules(session, rows[1], fake, NOW, code_http=_code_http())
    assert len(fake.replies) == 2
    first = fake.replies[0][2]
    assert "FREE-TEST-CODE-1" not in first
    m = re.search(r"https://marketing\.getmaeen\.com/claim/([\w-]+)", first)
    assert m, first
    assert claim_codes.redeem(session, m.group(1), NOW) == "FREE-TEST-CODE-1"
    assert "/claim/" not in fake.replies[1][2]  # same person: no second link/code
    assert rows[1].dm_status == "skipped"


def test_platform_clients_parse_rows():
    def handler(request):
        url = str(request.url)
        if "youtube" in url:
            return httpx.Response(200, json={"items": [{"id": "T1", "snippet": {"topLevelComment": {
                "id": "C1", "snippet": {"textDisplay": "تجربة", "authorDisplayName": "sara",
                                        "authorChannelId": {"value": "UC1"},
                                        "publishedAt": "2026-12-21T10:00:00Z"}}}}]})
        if "tiktok" in url:
            return httpx.Response(200, json={"code": 0, "data": {"comments": [
                {"comment_id": 7, "text": "تجربة", "username": "sara", "user_id": 9,
                 "create_time": 1797840000}]}})
        return httpx.Response(404, json={})

    pc = PlatformCommentsClient(httpx.Client(transport=httpx.MockTransport(handler)))
    assert pc.comments("youtube", "VID", "T")[0]["text"] == "تجربة"
    assert pc.comments("tiktok", "VID", "T", "BIZ")[0]["author_name"] == "sara"
    with pytest.raises(Exception):
        pc.comments("linkedin", "urn:li:share:1", "T")  # no LinkedIn comment client at all


def test_linkedin_is_permanently_outside_the_trial_rule(client, session, fake_llm):
    assert svc.PLATFORMS == ("facebook", "instagram", "youtube", "tiktok")
    assert svc.CLAIM_PLATFORMS == ("youtube", "tiktok")
    pid, pub = _setup(client, session, fake_llm, "linkedin")
    c = SocialComment(project_id=uuid.UUID(pid), publication_id=pub.id, platform="linkedin",
                      external_id="C1", author_id="u1", author_name="sara", text="تجربة",
                      commented_at=NOW)
    session.add(c)
    session.commit()
    fake = FakePlatform({"VID1": [{"id": "C1", "text": "تجربة", "author_name": "sara",
                                   "author_id": "u1", "at": NOW.isoformat()}]})
    assert svc.apply_rules(session, c, fake, NOW, code_http=_code_http()) is False
    assert svc.sync(session, uuid.UUID(pid), fake) == {"new": 0, "by_rule": 0, "errors": 0}
    assert fake.replies == [] and c.trial_code is None


def test_sync_reads_youtube_comments_and_replies_with_link(client, session, fake_llm, monkeypatch):
    pid, pub = _setup(client, session, fake_llm, "youtube")
    monkeypatch.setattr(svc.trial_codes, "issue", lambda *a, **k: "FREE-SYNC-CODE")
    fake = FakePlatform({"VID1": [{"id": "C1", "text": "تجربة", "author_name": "sara",
                                   "author_id": "u1", "at": NOW.isoformat()}]})
    res = svc.sync(session, uuid.UUID(pid), fake)
    assert res == {"new": 1, "by_rule": 1, "errors": 0}
    assert "/claim/" in fake.replies[0][2] and "FREE-SYNC-CODE" not in fake.replies[0][2]


def test_sync_reads_youtube_channel_comments_without_publication(client, session, fake_llm, monkeypatch):
    """A Short uploaded by hand outside Marketing OS has no Publication row; the channel-wide
    scan must still catch its «تجربة» comment and reply with a claim link, never the code."""
    pid, pub = _setup(client, session, fake_llm, "youtube")
    session.delete(pub)
    session.commit()
    monkeypatch.setattr(svc.trial_codes, "issue", lambda *a, **k: "FREE-CHANNEL-CODE")

    class ChannelFake(FakePlatform):
        def youtube_channel_comments(self, channel_id, token, limit=50):
            assert channel_id == "ACC1"
            return [{"id": "YC1", "text": "تجربة", "author_name": "omar", "author_id": "u-omar",
                     "at": NOW.isoformat()},
                    {"id": "YC0", "text": "تجربة", "author_name": "old", "author_id": "u-old",
                     "at": (NOW - timedelta(days=30)).isoformat()}]

    fake = ChannelFake()
    res = svc.sync(session, uuid.UUID(pid), fake)
    assert res == {"new": 1, "by_rule": 1, "errors": 0}
    c = session.query(SocialComment).filter_by(external_id="YC1").one()
    assert c.publication_id is None and c.dm_status == "sent"
    assert "/claim/" in fake.replies[0][2] and "FREE-CHANNEL-CODE" not in fake.replies[0][2]
    assert svc.sync(session, uuid.UUID(pid), fake)["new"] == 0  # dedupe on re-scan


def test_youtube_channel_comments_uses_all_threads_param():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"items": [{"id": "T1", "snippet": {"topLevelComment": {
            "id": "C1", "snippet": {"textDisplay": "تجربة", "authorDisplayName": "sara",
                                    "authorChannelId": {"value": "UC1"},
                                    "publishedAt": "2026-12-22T08:17:00Z"}}}}]})

    pc = PlatformCommentsClient(httpx.Client(transport=httpx.MockTransport(handler)))
    rows = pc.youtube_channel_comments("UCchannel", "T")
    assert rows[0]["id"] == "C1" and rows[0]["text"] == "تجربة"
    assert "allThreadsRelatedToChannelId=UCchannel" in seen["url"]
