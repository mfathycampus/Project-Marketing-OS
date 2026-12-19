import hashlib

from app.config import settings
from app.models import Project

KEY = "test-key-not-a-secret"


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "integration_api_key_hash",
                        hashlib.sha256(KEY.encode()).hexdigest())


def test_integration_disabled_without_hash(client, monkeypatch):
    monkeypatch.setattr(settings, "integration_api_key_hash", "")
    assert client.get("/api/v1/integration/projects").status_code == 503


def test_integration_requires_key(client, monkeypatch):
    _enable(monkeypatch)
    assert client.get("/api/v1/integration/projects").status_code == 401
    assert client.get("/api/v1/integration/projects",
                      headers={"X-API-Key": "wrong"}).status_code == 401


def test_calendar_and_draft(client, session, monkeypatch):
    _enable(monkeypatch)
    p = Project(name="Maeen")
    session.add(p); session.commit()
    h = {"X-API-Key": KEY}
    r = client.get("/api/v1/integration/projects", headers=h)
    assert r.status_code == 200 and r.json()[0]["name"] == "Maeen"
    r = client.post(f"/api/v1/integration/projects/{p.id}/drafts", headers=h,
                    json={"platform": "instagram", "headline": "Hook",
                          "caption": "Caption", "planned_date": "2026-12-24"})
    assert r.status_code == 201 and r.json()["status"] == "pending_approval"
    r = client.get(f"/api/v1/integration/projects/{p.id}/calendar", headers=h)
    assert r.status_code == 200
    assert r.json()["items"][0]["headline"] == "Hook"
    assert r.json()["publications"] == []  # draft creation never publishes/schedules
