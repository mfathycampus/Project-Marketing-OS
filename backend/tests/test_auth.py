import base64

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app


def _basic(u, p):
    return {"Authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()}


def test_open_when_no_password(monkeypatch):
    monkeypatch.setattr(settings, "app_password", "")
    assert TestClient(app).get("/api/v1/projects").status_code != 401


def test_protected_when_password_set(monkeypatch):
    monkeypatch.setattr(settings, "app_password", "s3cret")
    c = TestClient(app)
    assert c.get("/api/v1/projects").status_code == 401
    assert c.get("/api/v1/projects", headers=_basic("admin", "bad")).status_code == 401
    assert c.get("/api/v1/projects", headers=_basic("admin", "s3cret")).status_code != 401


def test_public_paths_stay_open(monkeypatch):
    monkeypatch.setattr(settings, "app_password", "s3cret")
    c = TestClient(app)
    assert c.get("/health").status_code == 200
    assert c.get("/api/v1/meta/callback?state=x").status_code != 401
    uid = "12345678-1234-1234-1234-123456789012"
    assert c.get(f"/api/v1/content-items/{uid}/design/image?format=jpeg").status_code != 401
    # Instagram downloads the Reel from this URL without our password
    assert c.get(f"/api/v1/content-items/{uid}/video").status_code != 401
    assert c.get("/api/v1/linkedin/callback?state=x").status_code != 401
    # ...but only reading is open
    assert c.post(f"/api/v1/content-items/{uid}/video").status_code == 401
    assert c.post(f"/api/v1/content-items/{uid}/design").status_code == 401
    assert c.get("/api/v1/projects").status_code == 401
