"""Per-project membership: admins see every project; reviewers and editors only the projects they work on, and a
project they are not on answers 404 everywhere (its posts, publications, media, lists)."""
import uuid

import pytest
import sqlalchemy as sa

from app import db
from app.models import ContentItem, User
from tests.test_api import REQ, campaign_payload
from tests.test_users import add_user, fresh_throttle, login  # noqa: F401 - fixture


def _uid(name):
    with db.SessionLocal() as s:
        return str(s.scalar(sa.select(User.id).where(User.username == name)))


@pytest.fixture
def world(client, fake_llm):
    add_user("boss", "admin")
    add_user("ali", "editor")
    add_user("sara", "reviewer")
    boss = login("boss")
    a = boss.post("/api/v1/projects", json={"name": "أ"}).json()["id"]
    b = boss.post("/api/v1/projects", json={"name": "ب"}).json()["id"]
    fake_llm.responses += [campaign_payload(n=1), campaign_payload(n=1)]
    item_a = boss.post(f"/api/v1/projects/{a}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    item_b = boss.post(f"/api/v1/projects/{b}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    r = boss.put(f"/api/v1/users/{_uid('ali')}/projects", json={"project_ids": [a]})
    assert r.status_code == 200 and r.json()["project_ids"] == [a]
    return {"boss": boss, "a": a, "b": b, "item_a": item_a, "item_b": item_b}


def test_a_member_sees_only_their_projects(world, fake_llm):
    ali, a, b = login("ali"), world["a"], world["b"]
    assert [p["id"] for p in ali.get("/api/v1/projects").json()] == [a]
    assert ali.get(f"/api/v1/projects/{a}").status_code == 200
    for url in (f"/api/v1/projects/{b}", f"/api/v1/projects/{b}/calendar", f"/api/v1/projects/{b}/results",
                f"/api/v1/projects/{b}/voice", f"/api/v1/content-items/{world['item_b']}/history",
                f"/api/v1/content-items/{world['item_b']}/design/image", f"/api/v1/media?project_id={b}"):
        assert ali.get(url).status_code == 404, url
    assert ali.patch(f"/api/v1/content-items/{world['item_b']}", json={"headline": "x"}).status_code == 404
    assert ali.patch(f"/api/v1/content-items/{world['item_a']}", json={"headline": "عنوان"}).status_code == 200
    assert [d["id"] for d in ali.get("/api/v1/dashboard").json()["projects"]] == [a]


def test_someone_on_no_project_sees_none_and_the_admin_sees_all(world):
    sara = login("sara")
    assert sara.get("/api/v1/projects").json() == [] and sara.get("/api/v1/dashboard").json()["projects"] == []
    assert sara.get(f"/api/v1/projects/{world['a']}").status_code == 404
    names = {p["id"] for p in world["boss"].get("/api/v1/projects").json()}
    assert {world["a"], world["b"]} <= names


def test_a_new_project_belongs_to_its_creator(world):
    sara = login("sara")
    c = sara.post("/api/v1/projects", json={"name": "ج"}).json()["id"]
    assert [p["id"] for p in sara.get("/api/v1/projects").json()] == [c]
    assert c not in [p["id"] for p in login("ali").get("/api/v1/projects").json()]


def test_only_an_admin_decides_who_works_on_what(world):
    ali = login("ali")
    assert ali.put(f"/api/v1/users/{_uid('ali')}/projects", json={"project_ids": [world["b"]]}).status_code == 403
    r = world["boss"].put(f"/api/v1/users/{_uid('ali')}/projects", json={"project_ids": [world["b"]]})
    assert r.json()["project_ids"] == [world["b"]]
    assert [p["id"] for p in ali.get("/api/v1/projects").json()] == [world["b"]]  # taken off A at once
    assert world["boss"].put(f"/api/v1/users/{_uid('ali')}/projects",
                             json={"project_ids": [str(uuid.uuid4())]}).status_code == 422


def test_media_of_other_projects_is_hidden(world, isolated_media_library):
    from PIL import Image
    import io

    buf = io.BytesIO()
    Image.new("RGB", (600, 600), "red").save(buf, "PNG")
    mine = isolated_media_library.add("a.png", buf.getvalue(), "صورة أ", project_id=world["a"])
    other = isolated_media_library.add("b.png", buf.getvalue(), "صورة ب", project_id=world["b"])
    ali = login("ali")
    assert [m["id"] for m in ali.get("/api/v1/media").json()] == [mine["id"]]
    assert ali.get(f"/api/v1/media/{other['id']}/poster").status_code == 404
    assert ali.get(f"/api/v1/media/{mine['id']}/poster").status_code == 200
    assert ali.patch(f"/api/v1/media/{mine['id']}", json={"project_id": world["b"], "move_project": True}).status_code == 404


def test_upgrade_keeps_everyone_on_every_project(tmp_path, monkeypatch):
    """0027 gives every existing non-admin user every existing project: nobody loses access on upgrade."""
    from alembic import command
    from alembic.config import Config

    from app.config import settings
    from tests.test_publication_uniqueness import _BACKEND

    url = f"sqlite:///{tmp_path / 'm.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    cfg = Config()
    cfg.set_main_option("script_location", str(_BACKEND / "migrations"))
    command.upgrade(cfg, "0026")
    eng = sa.create_engine(url)
    with eng.begin() as c:
        cols = {col["name"] for col in sa.inspect(c).get_columns("projects")}
        for name in ("p1", "p2"):
            row = {"id": uuid.uuid4().hex, "name": name, "t": "2030-01-01"}
            extra = ", status" if "status" in cols else ""
            c.execute(sa.text(f"INSERT INTO projects (id, owner_id, name, timezone, created_at, updated_at{extra}) "
                              f"VALUES (:id, 'default', :name, 'Asia/Riyadh', :t, :t{', :s' if extra else ''})"),
                      {**row, **({"s": "active"} if extra else {})})
        for name, role in (("boss", "admin"), ("ali", "editor"), ("sara", "reviewer")):
            c.execute(sa.text("INSERT INTO users (id, username, name, role, password_hash, active, created_at, "
                              "updated_at) VALUES (:id, :u, :u, :r, 'x', 1, '2030-01-01', '2030-01-01')"),
                      {"id": uuid.uuid4().hex, "u": name, "r": role})
    command.upgrade(cfg, "0027")
    with eng.connect() as c:
        rows = c.execute(sa.text("SELECT u.username, count(*) FROM project_members m JOIN users u ON u.id = m.user_id "
                                 "GROUP BY u.username ORDER BY u.username")).all()
    assert [tuple(r) for r in rows] == [("ali", 2), ("sara", 2)]  # the admin needs none: admins see all
    command.downgrade(cfg, "0026")
    command.upgrade(cfg, "0027")
