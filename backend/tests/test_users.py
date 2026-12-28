"""Users, roles, browser sessions, CSRF, login throttling and the audit log."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db, security
from app.main import app
from app.models import AuditEvent, LoginFailure, User
from tests.test_api import REQ, campaign_payload, make_project

PW = "a-long-password-1"


@pytest.fixture(autouse=True)
def fresh_throttle():
    with db.SessionLocal() as s:
        s.query(LoginFailure).delete()
        s.commit()


def add_user(username, role, password=PW, active=True):
    with db.SessionLocal() as s:
        s.add(User(username=username, name=username, role=role, password_hash=security.hash_password(password),
                   active=active))
        s.commit()


def login(username, password=PW):
    c = TestClient(app, base_url="https://testserver")
    r = c.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = r.json()["csrf"]
    return c


def test_password_hashing():
    h = security.hash_password(PW)
    assert h.startswith("scrypt$") and PW not in h
    assert security.verify_password(PW, h) and not security.verify_password("nope", h)


def test_open_mode_until_a_user_exists(client):
    assert client.get("/api/v1/auth/me").json()["mode"] == "open"
    assert client.get("/api/v1/projects").status_code == 200


def test_bootstrap_admin_from_app_password():
    with db.SessionLocal() as s:
        assert security.bootstrap_admin(s, "admin", PW) is True
        assert security.bootstrap_admin(s, "admin", PW) is False  # only once
        assert s.scalar(select(User)).role == "admin"


def test_login_session_csrf_and_logout(fake_llm):
    add_user("boss", "admin")
    anon = TestClient(app, base_url="https://testserver")
    assert anon.get("/api/v1/projects").status_code == 401
    assert anon.get("/api/v1/auth/me").json() == {"auth": True, "user": None, "csrf": "", "mode": "users"}
    assert anon.get("/ui/").status_code == 200  # the login page itself is public
    c = login("boss")
    assert c.cookies.get(security.SESSION_COOKIE)
    me = c.get("/api/v1/auth/me").json()
    assert me["user"]["username"] == "boss" and me["csrf"]
    assert c.get("/api/v1/projects").status_code == 200
    # a change without the CSRF header (what a forged cross-site request looks like) is refused
    no_csrf = c.post("/api/v1/projects", json={"name": "x"}, headers={"X-CSRF-Token": ""})
    assert no_csrf.status_code == 403
    assert c.post("/api/v1/projects", json={"name": "x"}).status_code == 201
    c.post("/api/v1/auth/logout")
    assert c.get("/api/v1/projects").status_code == 401


def test_wrong_password_and_throttle():
    add_user("boss", "admin")
    c = TestClient(app)
    for _ in range(security.MAX_FAILURES):
        assert c.post("/api/v1/auth/login", json={"username": "boss", "password": "wrong"}).status_code == 401
    assert c.post("/api/v1/auth/login", json={"username": "boss", "password": PW}).status_code == 429
    with db.SessionLocal() as s:
        assert s.scalar(select(AuditEvent).where(AuditEvent.action == "login_failed"))


def test_throttle_survives_restart_and_sweeps_old_rows():
    """The lockout lives in the database, not a process-local dict: a fresh process (new TestClient,
    nothing shared but the DB) still sees the same count, and rows past the window don't linger forever."""
    add_user("boss", "admin")
    for _ in range(security.MAX_FAILURES):
        TestClient(app).post("/api/v1/auth/login", json={"username": "boss", "password": "wrong"})
    # a brand-new client/process is blocked too: the counter isn't kept in memory
    assert TestClient(app).post("/api/v1/auth/login", json={"username": "boss", "password": PW}).status_code == 429
    with db.SessionLocal() as s:
        assert s.query(LoginFailure).count() == security.MAX_FAILURES
        # simulate the rows having aged out of the window
        from datetime import datetime, timedelta, timezone
        s.query(LoginFailure).update({"at": datetime.now(timezone.utc) - timedelta(seconds=security.WINDOW_S + 1)})
        s.commit()
    assert TestClient(app).post("/api/v1/auth/login", json={"username": "boss", "password": PW}).status_code == 200
    # a successful login (or the next failure anywhere) swept the stale rows away
    with db.SessionLocal() as s:
        assert s.query(LoginFailure).count() == 0


def test_inactive_user_cannot_log_in():
    add_user("boss", "admin")
    add_user("gone", "editor", active=False)
    r = TestClient(app).post("/api/v1/auth/login", json={"username": "gone", "password": PW})
    assert r.status_code == 401


def test_roles(fake_llm):
    from app.api.routes import get_llm
    app.dependency_overrides[get_llm] = lambda: fake_llm
    add_user("boss", "admin")
    add_user("writer", "editor")
    add_user("checker", "reviewer")
    admin, editor, reviewer = login("boss"), login("writer"), login("checker")
    pid = make_project(admin)
    for name in ("writer", "checker"):  # they work on this project (an admin decides who works on what)
        with db.SessionLocal() as s:
            uid = s.scalar(select(User.id).where(User.username == name))
        assert admin.put(f"/api/v1/users/{uid}/projects", json={"project_ids": [pid]}).status_code == 200
    fake_llm.responses.append(campaign_payload(n=1))
    body = editor.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()  # editor writes
    iid = body["items"][0]["id"]
    from app.models import ContentItem
    with db.SessionLocal() as s:  # pretend it is designed and sent for approval
        s.get(ContentItem, __import__("uuid").UUID(iid)).status = "pending_approval"
        s.commit()
    r = editor.post(f"/api/v1/content-items/{iid}/approve")
    assert r.status_code == 403 and "كاتب" in r.json()["detail"]
    assert reviewer.post(f"/api/v1/content-items/{iid}/approve").status_code == 200
    # admin-only areas
    assert reviewer.get("/api/v1/users").status_code == 403
    assert editor.get("/api/v1/meta/connect", params={"project_id": pid}).status_code == 403
    assert reviewer.delete(f"/api/v1/projects/{pid}").status_code == 403
    assert editor.put(f"/api/v1/projects/{pid}/autopilot", json={"enabled": True}).status_code == 403
    # who did it is recorded: the audit log and the item's history
    log = admin.get("/api/v1/audit").json()
    approve = next(e for e in log if e["action"] == "POST /content-items/{item_id}/approve" and e["status"] == 200)
    assert approve["username"] == "checker" and approve["params"]["item_id"] == iid
    denied = next(e for e in log if e["path"].endswith(f"{iid}/approve") and e["status"] == 403)
    assert denied["username"] == "writer"
    history = admin.get(f"/api/v1/content-items/{iid}/history").json()
    assert history[-1]["to"] == "approved" and history[-1]["by"] == "checker"
    app.dependency_overrides.clear()


def test_user_management():
    add_user("boss", "admin")
    admin = login("boss")
    r = admin.post("/api/v1/users", json={"username": "sara", "name": "سارة", "role": "reviewer", "password": "short"})
    assert r.status_code == 422  # too short
    sara = admin.post("/api/v1/users", json={"username": "sara", "name": "سارة", "role": "reviewer", "password": PW}).json()
    assert sara["role_ar"] == "مراجع"
    assert admin.post("/api/v1/users", json={"username": "sara", "role": "editor", "password": PW}).status_code == 409
    s_client = login("sara")
    assert s_client.get("/api/v1/projects").status_code == 200
    # deactivating signs her out at once
    admin.patch(f"/api/v1/users/{sara['id']}", json={"active": False})
    assert s_client.get("/api/v1/projects").status_code == 401
    # the last admin cannot be removed
    boss_id = next(u["id"] for u in admin.get("/api/v1/users").json() if u["username"] == "boss")
    assert admin.patch(f"/api/v1/users/{boss_id}", json={"role": "editor"}).status_code == 409


def test_change_own_password():
    add_user("boss", "admin")
    c = login("boss")
    assert c.post("/api/v1/auth/password", json={"current": "bad", "new": "another-long-pass"}).status_code == 400
    assert c.post("/api/v1/auth/password", json={"current": PW, "new": "another-long-pass"}).status_code == 200
    login("boss", "another-long-pass")


def test_security_headers_and_public_paths():
    add_user("boss", "admin")
    c = TestClient(app)
    r = c.get("/health")
    assert r.status_code == 200 and r.headers["X-Frame-Options"] == "DENY" and "frame-ancestors" in r.headers["Content-Security-Policy"]
    assert "cdn.jsdelivr.net" not in r.headers["Content-Security-Policy"]  # CDN allowed only on docs pages
    assert "cdn.jsdelivr.net" in c.get("/docs").headers["Content-Security-Policy"]
    docs = login("boss").get("/docs")
    assert docs.status_code == 200
    assert "requestInterceptor" in docs.text and "/api/v1/auth/me" in docs.text
    assert "X-CSRF-Token" in docs.text  # Swagger writes (e.g. bulk-delete) carry the session CSRF
    assert c.get("/health/ready").status_code in (200, 503)  # for an outside uptime monitor
    uid = "12345678-1234-1234-1234-123456789012"
    from app.security.links import sign_query

    assert c.get(f"/api/v1/content-items/{uid}/video?{sign_query(uid, 'video')}").status_code != 401  # Instagram
    assert c.get(f"/api/v1/content-items/{uid}/video").status_code == 401  # but not anyone with the id
    assert c.post(f"/api/v1/content-items/{uid}/video").status_code == 401
