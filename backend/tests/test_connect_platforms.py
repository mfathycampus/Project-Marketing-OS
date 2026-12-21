"""YouTube/TikTok OAuth connection + LinkedIn redirect/scope diagnosis. Mocked HTTP only."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest

from app.config import settings
from app.designs.canva.crypto import decrypt, encrypt
from app.models import SocialConnection
from app.publishing.service import external_id_from_url
from app.social import connect, linkedin
from app.social.platform_comments import PlatformCommentsClient


@pytest.fixture(autouse=True)
def cfg(monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", "k" * 40)
    monkeypatch.setattr(settings, "public_base_url", "https://marketing.getmaeen.com")
    monkeypatch.setattr(settings, "claim_base_url", "")
    monkeypatch.setattr(settings, "youtube_client_id", "YID")
    monkeypatch.setattr(settings, "youtube_client_secret", "YSEC")
    monkeypatch.setattr(settings, "youtube_redirect_uri", "")
    monkeypatch.setattr(settings, "tiktok_client_id", "TID")
    monkeypatch.setattr(settings, "tiktok_client_secret", "TSEC")
    monkeypatch.setattr(settings, "tiktok_authorize_url",
                        "https://business-api.tiktok.com/portal/auth?app_id=TID")
    monkeypatch.setattr(settings, "tiktok_redirect_uri", "")


def test_redirect_uris_are_production_and_tiktok_ends_with_slash(monkeypatch):
    assert connect.redirect_uri("youtube") == "https://marketing.getmaeen.com/api/v1/youtube/callback"
    assert connect.redirect_uri("tiktok") == "https://marketing.getmaeen.com/api/v1/tiktok/callback/"
    # stale localhost LinkedIn config must not be sent from production (the "Bummer" cause)
    monkeypatch.setattr(settings, "linkedin_redirect_uri", "http://localhost:8000/api/v1/linkedin/callback")
    assert linkedin.redirect_uri() == "https://marketing.getmaeen.com/api/v1/linkedin/callback"
    assert "redirect_uri=https%3A%2F%2Fmarketing.getmaeen.com" in linkedin.login_url(uuid.uuid4())


def test_linkedin_status_names_missing_feed_scopes(client, monkeypatch):
    monkeypatch.setattr(settings, "linkedin_client_id", "LID")
    monkeypatch.setattr(settings, "linkedin_client_secret", "LSEC")
    monkeypatch.setattr(settings, "linkedin_scopes",
                        "r_organization_social w_organization_social rw_organization_admin")
    body = client.get("/api/v1/linkedin/status").json()
    assert body["missing_scopes"] == ["r_organization_social_feed", "w_organization_social_feed"]
    assert body["redirect_uri"].startswith("https://marketing.getmaeen.com/")


def test_status_shows_setup_instead_of_dead_button(client, monkeypatch):
    monkeypatch.setattr(settings, "youtube_client_id", "")
    body = client.get("/api/v1/youtube/status").json()
    assert body["configured"] is False and body["missing"] == ["YOUTUBE_CLIENT_ID"]
    assert body["redirect_uri"].endswith("/api/v1/youtube/callback") and body["setup"]


def test_youtube_login_url_and_callback_saves_refresh(client, monkeypatch):
    pid = client.post("/api/v1/projects", json={"name": "P"}).json()["id"]
    url = connect.youtube_login_url(uuid.UUID(pid))
    q = parse_qs(urlparse(url).query)
    assert q["scope"] == [connect.YOUTUBE_SCOPE] and q["access_type"] == ["offline"]
    assert q["prompt"] == ["consent"]
    monkeypatch.setattr(connect.ConnectClient, "youtube_exchange",
                        lambda self, code: {"access_token": "A", "refresh_token": "R", "expires_in": 3600})
    monkeypatch.setattr(connect.ConnectClient, "youtube_channel",
                        lambda self, tok: {"id": "UC1", "name": "@maeen_app"})
    state = connect.make_state("youtube", uuid.UUID(pid))
    r = client.get("/api/v1/youtube/callback", params={"state": state, "code": "c"}, follow_redirects=False)
    assert r.headers["location"].endswith("publish?connected=1")
    conns = client.get(f"/api/v1/projects/{pid}/social-connections").json()
    assert conns[0]["platform"] == "youtube" and conns[0]["account_name"] == "@maeen_app"
    assert "token" not in json.dumps(conns)


def test_youtube_callback_without_refresh_token_is_refused(client, monkeypatch):
    pid = client.post("/api/v1/projects", json={"name": "P"}).json()["id"]
    monkeypatch.setattr(connect.ConnectClient, "youtube_exchange",
                        lambda self, code: {"access_token": "A", "expires_in": 3600})
    state = connect.make_state("youtube", uuid.UUID(pid))
    loc = unquote(client.get("/api/v1/youtube/callback", params={"state": state, "code": "c"},
                             follow_redirects=False).headers["location"])
    assert "yt_error=" in loc and "refresh token" in loc
    assert client.get(f"/api/v1/projects/{pid}/social-connections").json() == []


def test_tiktok_login_url_state_and_callback_scope_gate(client, monkeypatch):
    pid = client.post("/api/v1/projects", json={"name": "P"}).json()["id"]
    q = parse_qs(urlparse(connect.tiktok_login_url(uuid.UUID(pid))).query)
    assert q["disable_auto_auth"] == ["1"] and connect.read_state("tiktok", q["state"][0]) == uuid.UUID(pid)
    state = connect.make_state("tiktok", uuid.UUID(pid))
    # missing comment scopes: refused with the names, nothing saved
    monkeypatch.setattr(connect.ConnectClient, "tiktok_exchange",
                        lambda self, code: {"access_token": "A", "refresh_token": "R", "open_id": "OID",
                                            "scope": "video.list", "expires_in": 86400})
    loc = unquote(client.get("/api/v1/tiktok/callback/", params={"state": state, "auth_code": "c"},
                             follow_redirects=False).headers["location"])
    assert "tt_error=" in loc and "comment.list" in loc
    assert client.get(f"/api/v1/projects/{pid}/social-connections").json() == []
    monkeypatch.setattr(connect.ConnectClient, "tiktok_exchange",
                        lambda self, code: {"access_token": "A", "refresh_token": "R", "open_id": "OID",
                                            "scope": "comment.list,comment.list.manage", "expires_in": 86400})
    r = client.get("/api/v1/tiktok/callback/", params={"state": state, "auth_code": "c"},
                   follow_redirects=False)
    assert r.headers["location"].endswith("publish?connected=1")
    conns = client.get(f"/api/v1/projects/{pid}/social-connections").json()
    assert conns[0]["platform"] == "tiktok"


def test_fresh_token_refreshes_expired_youtube(session, monkeypatch):
    pid = uuid.uuid4()
    conn = SocialConnection(project_id=pid, platform="youtube", account_id="UC1", account_name="@m",
                            token_enc=encrypt("OLD"), refresh_token_enc=encrypt("R"),
                            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    session.add(conn)
    session.commit()
    fake = connect.ConnectClient(httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"access_token": "NEW", "expires_in": 3600}))))
    assert connect.fresh_token(session, conn, fake) == "NEW"
    assert decrypt(conn.token_enc) == "NEW" and decrypt(conn.refresh_token_enc) == "R"


def test_tiktok_reply_sends_video_id_to_create_endpoint():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"code": 0, "data": {"comment_id": "99"}})

    pc = PlatformCommentsClient(httpx.Client(transport=httpx.MockTransport(handler)))
    assert pc.reply_comment("tiktok", "C1", "T", "رابط", "OID", object_id="VID1") == "99"
    assert seen["path"].endswith("/business/comment/reply/create/")
    assert seen["body"] == {"business_id": "OID", "video_id": "VID1", "comment_id": "C1", "text": "رابط"}


def test_external_id_from_manual_urls():
    assert external_id_from_url("youtube", "https://www.youtube.com/shorts/H-zxsw0An70") == "H-zxsw0An70"
    assert external_id_from_url("youtube", "https://youtu.be/abc123XYZ?t=3") == "abc123XYZ"
    assert external_id_from_url("youtube", "https://www.youtube.com/watch?v=abc123XYZ") == "abc123XYZ"
    assert external_id_from_url("tiktok", "https://www.tiktok.com/@maeen_app/video/7345678901234567890") \
        == "7345678901234567890"
    assert external_id_from_url(
        "linkedin", "https://www.linkedin.com/feed/update/urn%3Ali%3Ashare%3A123456/") == "urn:li:share:123456"
    assert external_id_from_url("tiktok", "https://www.tiktok.com/@maeen_app") is None
