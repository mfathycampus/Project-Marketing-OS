"""Renders queued studio videos one at a time. The queue lives on disk (meta.json), so nothing is lost on a
restart: a video interrupted mid-render goes back to the queue once."""
import logging
import threading

from app import heartbeat
from app.heavy import HEAVY

log = logging.getLogger("studio-worker")


class StudioWorker:
    name = "studio"
    poll_s = 2.0

    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        from app.studio.service import get_studio

        try:
            n = get_studio().recover()
            if n:
                log.info("studio: %s interrupted video(s) back in the queue", n)
        except Exception:  # noqa: BLE001
            log.exception("studio recovery failed")
        self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
        heartbeat.register(self.name, self._thread, self.poll_s * 3)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        heartbeat.unregister(self.name)

    def process_one(self) -> bool:
        from app.studio.service import get_studio

        studio = get_studio()
        meta = studio.next_queued()
        if meta is None:
            return False
        with heartbeat.busy(self.name), HEAVY:
            studio.run(meta)
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            heartbeat.beat(self.name)
            try:
                busy = self.process_one()
            except Exception:  # noqa: BLE001
                log.exception("studio worker loop error")
                busy = False
            if not busy:
                self._stop.wait(self.poll_s)
