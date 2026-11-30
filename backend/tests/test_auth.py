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


def test_legacy_password_locks_after_repeated_failures(monkeypatch):
    """The single-password mode (before the first user exists) gets the same 5-tries lockout as the login form."""
    from app import db
    from app.models import LoginFailure
    monkeypatch.setattr(settings, "app_password", "s3cret")
    c = TestClient(app)
    for _ in range(5):
        assert c.get("/api/v1/projects", headers=_basic("admin", "bad")).status_code == 401
    # now even the right password waits out the window
    assert c.get("/api/v1/projects", headers=_basic("admin", "s3cret")).status_code == 429
    with db.SessionLocal() as s:
        s.query(LoginFailure).delete()
        s.commit()
    assert c.get("/api/v1/projects", headers=_basic("admin", "s3cret")).status_code != 401


def test_public_paths_stay_open(monkeypatch):
    monkeypatch.setattr(settings, "app_password", "s3cret")
    c = TestClient(app)
    assert c.get("/health").status_code == 200
    assert c.get("/api/v1/meta/callback?state=x").status_code != 401
    uid = "12345678-1234-1234-1234-123456789012"
    from app.security.links import sign_query

    # Instagram downloads the picture and the Reel without our password, with a link this server signed
    assert c.get(f"/api/v1/content-items/{uid}/design/image?format=jpeg&{sign_query(uid, 'design')}").status_code != 401
    assert c.get(f"/api/v1/content-items/{uid}/video?{sign_query(uid, 'video')}").status_code != 401
    # ...the post's id alone, a signature for the other file, or an expired one is not enough
    assert c.get(f"/api/v1/content-items/{uid}/video").status_code == 401
    assert c.get(f"/api/v1/content-items/{uid}/video?{sign_query(uid, 'design')}").status_code == 401
    assert c.get(f"/api/v1/content-items/{uid}/video?{sign_query(uid, 'video', seconds=-10)}").status_code == 401
    assert c.get("/api/v1/linkedin/callback?state=x").status_code != 401
    # ...but only reading is open
    assert c.post(f"/api/v1/content-items/{uid}/video").status_code == 401
    assert c.post(f"/api/v1/content-items/{uid}/design").status_code == 401
    assert c.get("/api/v1/projects").status_code == 401
