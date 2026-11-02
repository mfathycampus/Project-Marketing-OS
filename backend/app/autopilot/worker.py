"""Runs the autopilot for every enabled project every AUTOPILOT_INTERVAL_S seconds."""
import logging
import threading
import time

from app import heartbeat
from app.config import settings

log = logging.getLogger("autopilot")


class AutopilotWorker:
    name = "autopilot"
    tick_s = 5.0

    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
        heartbeat.register(self.name, self._thread, self.tick_s * 3)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        heartbeat.unregister(self.name)

    def _loop(self) -> None:
        from app.autopilot.service import tick_all

        next_run = time.monotonic() + 30  # let the other workers settle after start-up
        while not self._stop.is_set():
            heartbeat.beat(self.name)
            if settings.autopilot_interval_s > 0 and time.monotonic() >= next_run:
                next_run = time.monotonic() + settings.autopilot_interval_s
                try:
                    with heartbeat.busy(self.name):
                        n = tick_all()
                    if n:
                        log.info("autopilot checked %s project(s)", n)
                except Exception:  # noqa: BLE001
                    log.exception("autopilot loop error")
            self._stop.wait(self.tick_s)
