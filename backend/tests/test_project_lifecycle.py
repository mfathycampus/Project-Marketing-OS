"""Archive pauses a project; restore brings it back; delete removes everything it owns."""
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app import models
from app.models import ContentItem, Publication, SocialConnection
from tests.test_publishing import approved  # noqa: F401 - fixture


def counts(session):
    out = {}
    for name in ("Campaign", "ContentItem", "ContentVariant", "ContentStatusHistory", "DesignAsset", "DesignJob",
                 "Publication", "PublicationAttempt", "AIRun", "AutopilotSettings", "PerformanceAlert",
                 "SocialConnection", "CampaignJob", "Lesson", "PostMetric", "BrandProfile", "Product", "BrandRule"):
        out[name] = session.scalar(select(func.count()).select_from(getattr(models, name)))
    return out


def test_archive_cancels_future_posts_and_restore_brings_the_project_back(client, approved, session):  # noqa: F811
    pid, body = approved
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={})
    r = client.post(f"/api/v1/projects/{pid}/archive").json()
    assert r == {"status": "archived", "cancelled_publications": 2}
    assert client.get("/api/v1/projects").json() == []
    assert [p["id"] for p in client.get("/api/v1/projects", params={"include_archived": True}).json()] == [pid]
    assert {p.status for p in session.scalars(select(Publication))} == {"cancelled"}
    # the autopilot does nothing for an archived project
    client.put(f"/api/v1/projects/{pid}/autopilot", json={"enabled": True})
    from app.autopilot.service import tick
    assert tick(session, uuid.UUID(pid))["enabled"] is False
    assert client.post(f"/api/v1/projects/{pid}/restore").json()["status"] == "active"
    assert [p["id"] for p in client.get("/api/v1/projects").json()] == [pid]


def test_delete_removes_everything_the_project_owns(client, approved, session, isolated_media_library, tmp_path):  # noqa: F811
    pid, body = approved
    other = client.post("/api/v1/projects", json={"name": "مشروع آخر"}).json()["id"]
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={})
    client.put(f"/api/v1/projects/{pid}/autopilot", json={"enabled": True})
    session.add(SocialConnection(project_id=uuid.UUID(pid), platform="facebook", account_id="1", token_enc="x"))
    session.commit()
    from tests.test_media import png
    mine = isolated_media_library.add("shot.png", png(), "لقطة", project_id=pid)
    theirs = isolated_media_library.add("shot.png", png(), "لقطة", project_id=other)
    before = counts(session)
    assert before["ContentItem"] == 2 and before["Publication"] == 2

    summary = client.get(f"/api/v1/projects/{pid}/delete-summary").json()
    assert summary["content_items"] == 2 and summary["scheduled"] == 2 and summary["media"] == 1
    assert client.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": "خطأ"}).status_code == 422
    assert client.request("DELETE", f"/api/v1/projects/{pid}",
                          json={"confirm_name": summary["name"]}).status_code == 204
    session.expire_all()
    after = counts(session)
    assert all(v == 0 for k, v in after.items() if k not in ("BrandProfile",)), after
    assert client.get(f"/api/v1/projects/{pid}").status_code == 404
    ids = {m["id"] for m in isolated_media_library.list()}
    assert mine["id"] not in ids and theirs["id"] in ids  # the other project's media is untouched
    assert client.get(f"/api/v1/projects/{other}").status_code == 200


def test_cannot_delete_while_a_post_is_publishing(client, approved, session):  # noqa: F811
    pid, body = approved
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/schedule-all", json={})
    pub = session.scalars(select(Publication)).first()
    pub.status = "publishing"
    session.commit()
    name = client.get(f"/api/v1/projects/{pid}").json()["name"]
    r = client.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": name})
    assert r.status_code == 409 and "يُنشر الآن" in r.json()["detail"]
