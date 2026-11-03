"""In-process liveness of the background workers, read by /health/ready.

Each worker registers its thread and calls `beat()` on every loop turn. A worker counts as stalled when its
thread died, or when it is idle and has not beaten for a while. A long job (a video render, a slow platform
call) is marked with `busy()` so it is never mistaken for a stall.
"""
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

STALE_AFTER_S = 120.0


@dataclass
class _State:
    thread: threading.Thread | None = None
    last_beat: float = field(default_factory=time.monotonic)
    busy_since: float | None = None
    stale_after: float = STALE_AFTER_S


_lock = threading.Lock()
_workers: dict[str, _State] = {}


def register(name: str, thread: threading.Thread, stale_after: float = STALE_AFTER_S) -> None:
    with _lock:
        _workers[name] = _State(thread=thread, stale_after=max(stale_after, STALE_AFTER_S))


def unregister(name: str) -> None:
    with _lock:
        _workers.pop(name, None)


def beat(name: str) -> None:
    with _lock:
        state = _workers.get(name)
        if state is not None:
            state.last_beat = time.monotonic()
    persist(name)


@contextmanager
def busy(name: str):
    with _lock:
        state = _workers.get(name)
        if state is not None:
            state.busy_since = time.monotonic()
    persist(name, force=True)
    try:
        yield
    finally:
        with _lock:
            state = _workers.get(name)
            if state is not None:
                state.busy_since = None
                state.last_beat = time.monotonic()
        persist(name, force=True)


def snapshot(now: float | None = None) -> dict[str, dict]:
    now = time.monotonic() if now is None else now
    out = {}
    with _lock:
        for name, s in _workers.items():
            alive = bool(s.thread and s.thread.is_alive())
            idle_for = round(now - s.last_beat, 1)
            busy_for = round(now - s.busy_since, 1) if s.busy_since is not None else None
            ok = alive and (busy_for is not None or idle_for <= s.stale_after)
            out[name] = {"ok": ok, "alive": alive, "seconds_since_beat": idle_for, "busy_seconds": busy_for}
    return out


# ---------------------------------------------------------------- shared with other processes
# When the workers run in their own process (systemd: marketing-os-worker), the web process cannot see their
# threads, so every worker also writes its beat to the `worker_heartbeats` table (at most every PERSIST_EVERY_S).

PERSIST_EVERY_S = 15.0
EXPECTED = ("design-worker", "publisher", "insights", "campaign-worker", "autopilot", "studio")
_persisted: dict[str, tuple[float, bool]] = {}


def persist(name: str, force: bool = False) -> None:
    """Write at most every PERSIST_EVERY_S, except right away when a job starts (so a long render is never
    mistaken for a stall). `force` is accepted for callers but the start-of-job rule covers it."""
    now = time.monotonic()
    with _lock:
        state = _workers.get(name)
        busy = state.busy_since is not None if state else False
        stale_after = state.stale_after if state else STALE_AFTER_S
    last_at, last_busy = _persisted.get(name, (0.0, False))
    if now - last_at < PERSIST_EVERY_S and not (busy and not last_busy):
        return
    _persisted[name] = (now, busy)
    try:
        import os
        import socket

        from app import db
        from app.models import WorkerHeartbeat

        with db.SessionLocal() as s:
            row = s.get(WorkerHeartbeat, name) or WorkerHeartbeat(name=name)
            row.beat_at, row.busy = db.utcnow(), busy
            row.stale_after, row.pid, row.host = stale_after, os.getpid(), socket.gethostname()[:100]
            s.merge(row)
            s.commit()
    except Exception:  # noqa: BLE001 - liveness reporting must never break a worker
        pass


def snapshot_db(now=None) -> dict[str, dict]:
    from app import db
    from app.models import WorkerHeartbeat

    now = now or db.utcnow()
    out = {}
    with db.SessionLocal() as s:
        rows = {r.name: r for r in s.query(WorkerHeartbeat).all()}
    for name in EXPECTED:
        r = rows.get(name)
        if r is None:
            out[name] = {"ok": False, "alive": False, "seconds_since_beat": None, "busy": False}
            continue
        beat = r.beat_at if r.beat_at.tzinfo else r.beat_at.replace(tzinfo=now.tzinfo)
        age = round((now - beat).total_seconds(), 1)
        # a busy worker persists only when it starts and ends the job: give a long render up to 2 hours
        ok = age <= max(r.stale_after, STALE_AFTER_S) + PERSIST_EVERY_S or (r.busy and age <= 7200)
        out[name] = {"ok": ok, "alive": ok, "seconds_since_beat": age, "busy": r.busy, "pid": r.pid}
    return out
