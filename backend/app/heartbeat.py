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


@contextmanager
def busy(name: str):
    with _lock:
        state = _workers.get(name)
        if state is not None:
            state.busy_since = time.monotonic()
    try:
        yield
    finally:
        with _lock:
            state = _workers.get(name)
            if state is not None:
                state.busy_since = None
                state.last_beat = time.monotonic()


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
