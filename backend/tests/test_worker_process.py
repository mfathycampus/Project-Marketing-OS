"""The worker process and the database heartbeats the web process reads."""
from datetime import timedelta

from fastapi.testclient import TestClient

from app import db, heartbeat
from app.config import settings
from app.main import app
from app.models import WorkerHeartbeat


def test_worker_process_builds_every_worker():
    from app.worker import build_workers

    assert sorted(w.name for w in build_workers()) == sorted(heartbeat.EXPECTED)


def test_ready_reads_database_heartbeats_when_workers_are_external(monkeypatch):
    monkeypatch.setattr(settings, "workers_external", True)
    c = TestClient(app)
    r = c.get("/health/ready")
    assert r.status_code == 503 and r.json()["mode"] == "external"  # no worker process has beaten yet
    now = db.utcnow()
    with db.SessionLocal() as s:
        for name in heartbeat.EXPECTED:
            s.add(WorkerHeartbeat(name=name, beat_at=now, busy=False, stale_after=15, pid=1, host="x"))
        s.commit()
    assert c.get("/health/ready").json()["status"] == "ok"
    with db.SessionLocal() as s:  # one worker silent for 10 minutes -> degraded
        s.get(WorkerHeartbeat, "publisher").beat_at = now - timedelta(minutes=10)
        s.commit()
    body = c.get("/health/ready").json()
    assert body["status"] == "degraded" and body["workers"]["publisher"]["ok"] is False
    with db.SessionLocal() as s:  # ...unless it is busy with a long job (a video render)
        s.get(WorkerHeartbeat, "publisher").busy = True
        s.commit()
    assert c.get("/health/ready").json()["status"] == "ok"


def test_heartbeat_persists_and_marks_busy(monkeypatch):
    import threading

    heartbeat._persisted.clear()
    t = threading.current_thread()
    heartbeat.register("studio", t)
    try:
        heartbeat.beat("studio")
        with db.SessionLocal() as s:
            assert s.get(WorkerHeartbeat, "studio").busy is False
        with heartbeat.busy("studio"):  # the start of a job is written at once, even inside the throttle
            with db.SessionLocal() as s:
                assert s.get(WorkerHeartbeat, "studio").busy is True
    finally:
        heartbeat.unregister("studio")
