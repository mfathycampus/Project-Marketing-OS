"""No double posting: the database allows one live publication per content item and platform."""
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from app.config import _BACKEND, settings
from app.db import utcnow
from app.models import ContentItem, Publication
from app.publishing import service
from tests.test_publishing import approved  # noqa: F401  (fixture)


def _pub(item_id, project_id, status="scheduled", platform="instagram"):
    return Publication(content_item_id=item_id, project_id=project_id, platform=platform, provider="manual",
                       status=status, scheduled_at=utcnow())


def _first_item(session, body):
    return session.get(ContentItem, uuid.UUID(body["items"][0]["id"]))


def test_database_rejects_a_second_live_publication(session, approved):  # noqa: F811
    _, body = approved
    item = _first_item(session, body)
    session.add(_pub(item.id, item.project_id))
    session.commit()
    session.add(_pub(item.id, item.project_id))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_history_rows_do_not_count(session, approved):  # noqa: F811
    _, body = approved
    item = _first_item(session, body)
    for status in ("cancelled", "failed", "cancelled", "scheduled"):
        session.add(_pub(item.id, item.project_id, status))
    session.add(_pub(item.id, item.project_id, platform="facebook"))  # another platform is another post
    session.commit()


def test_concurrent_writer_is_absorbed(session, approved, monkeypatch):  # noqa: F811
    """The web approval and the autopilot worker both saw "nothing scheduled" and both inserted."""
    _, body = approved
    item = _first_item(session, body)
    session.add(_pub(item.id, item.project_id, platform=item.platform))  # the other process won the race
    session.commit()

    real = service.schedule_item
    calls = []

    def racing(sess, it, hhmm=None):
        calls.append(1)
        if len(calls) == 1:  # our read happened before the other commit: it inserts blindly
            sess.add(_pub(it.id, it.project_id, platform=it.platform))
            return {"created": [], "skipped": []}
        return real(sess, it, hhmm)

    monkeypatch.setattr(service, "schedule_item", racing)
    result = service.schedule_item_committed(session, item)
    assert len(calls) == 2 and result["created"] == []
    live = session.scalars(sa.select(Publication).where(
        Publication.content_item_id == item.id, Publication.platform == item.platform,
        Publication.status.in_(service.ACTIVE))).all()
    assert len(live) == 1


def test_retry_cannot_revive_a_second_live_copy(client, session, approved):  # noqa: F811
    _, body = approved
    item = _first_item(session, body)
    failed = _pub(item.id, item.project_id, "failed", platform=item.platform)
    session.add(failed)
    session.commit()
    assert client.post(f"/api/v1/content-items/{item.id}/schedule",
                       json={"scheduled_at": "2030-01-01T10:00:00+00:00"}).status_code == 201
    r = client.post(f"/api/v1/publications/{failed.id}/retry")
    assert r.status_code == 409


def test_migration_closes_old_duplicates(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    cfg = Config()
    cfg.set_main_option("script_location", str(_BACKEND / "migrations"))
    command.upgrade(cfg, "0024")
    eng = sa.create_engine(url)
    item, project = uuid.uuid4().hex, uuid.uuid4().hex
    with eng.begin() as c:
        for i, status in enumerate(("scheduled", "published", "scheduled", "cancelled")):
            c.execute(sa.text(
                "INSERT INTO publications (id, content_item_id, project_id, platform, provider, status, scheduled_at, "
                "attempts, created_at, updated_at) VALUES (:id, :item, :p, 'instagram', 'manual', :s, "
                "'2030-01-01', 0, :t, :t)"), {"id": uuid.uuid4().hex, "item": item, "p": project, "s": status,
                                               "t": f"2030-01-0{i + 1}"})
    command.upgrade(cfg, "0025")
    with eng.connect() as c:
        rows = c.execute(sa.text("SELECT status, last_error FROM publications ORDER BY created_at")).all()
    assert [r.status for r in rows] == ["cancelled", "published", "cancelled", "cancelled"]
    assert "0025" in rows[0].last_error
    with pytest.raises(IntegrityError), eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO publications (id, content_item_id, project_id, platform, provider, status, scheduled_at, "
            "attempts, created_at, updated_at) VALUES (:id, :item, :p, 'instagram', 'manual', 'scheduled', "
            "'2030-01-01', 0, '2030-02-01', '2030-02-01')"), {"id": uuid.uuid4().hex, "item": item, "p": project})


def test_migration_keeps_the_old_error_and_goes_both_ways(tmp_path, monkeypatch):
    """0025 keeps what a closed duplicate said before; 0025/0026 can be undone and applied again (staging drill)."""
    url = f"sqlite:///{tmp_path / 'm.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    cfg = Config()
    cfg.set_main_option("script_location", str(_BACKEND / "migrations"))
    command.upgrade(cfg, "0024")
    eng = sa.create_engine(url)
    item, project = uuid.uuid4().hex, uuid.uuid4().hex
    with eng.begin() as c:
        for i, (status, err) in enumerate((("published", None), ("scheduled", "token expired"))):
            c.execute(sa.text(
                "INSERT INTO publications (id, content_item_id, project_id, platform, provider, status, scheduled_at, "
                "attempts, last_error, created_at, updated_at) VALUES (:id, :item, :p, 'instagram', 'manual', :s, "
                "'2030-01-01', 0, :e, :t, :t)"), {"id": uuid.uuid4().hex, "item": item, "p": project, "s": status,
                                                   "e": err, "t": f"2030-01-0{i + 1}"})
    command.upgrade(cfg, "head")
    with eng.connect() as c:
        closed = c.execute(sa.text("SELECT last_error FROM publications WHERE status = 'cancelled'")).scalar_one()
    assert closed.startswith("duplicate publication record closed by migration 0025") and closed.endswith("token expired")
    command.downgrade(cfg, "0024")
    with eng.connect() as c:
        assert "login_failures" not in sa.inspect(c).get_table_names()
    command.upgrade(cfg, "head")
    with eng.connect() as c:
        assert "login_failures" in sa.inspect(c).get_table_names()
        assert c.execute(sa.text("SELECT count(*) FROM publications")).scalar_one() == 2  # nothing deleted
