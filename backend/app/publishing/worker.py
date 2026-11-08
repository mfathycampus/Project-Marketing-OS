"""Scheduler: publishes due items. PostgreSQL/SQLite `publications` is the source of truth."""
import logging
import threading
import time

from app import heartbeat
from app.config import settings
from app.db import SessionLocal
from app.publishing import service

log = logging.getLogger("publisher")


def process_due() -> int:
    """Run every due publication; returns how many were handled."""
    n = 0
    with SessionLocal() as s:
        while (pid := service.claim_due(s)) is not None:
            service.run_publication(s, pid)
            n += 1
    return n


def refresh_metrics() -> dict:
    from app.insights.metrics import refresh

    with SessionLocal() as s:
        return refresh(s)


def monitor_alerts() -> int:
    from app.insights.alerts import monitor_all

    with SessionLocal() as s:
        return monitor_all(s)


class PublishingWorker:
    """Publishes due posts. Nothing slow (metrics, alerts) runs on this thread."""

    name = "publisher"

    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with SessionLocal() as s:
            service.recover_stuck(s)
        self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
        heartbeat.register(self.name, self._thread, settings.publish_poll_interval_s * 3)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        heartbeat.unregister(self.name)

    def _loop(self) -> None:
        while not self._stop.is_set():
            heartbeat.beat(self.name)
            try:
                with heartbeat.busy(self.name):
                    process_due()
            except Exception:  # noqa: BLE001
                log.exception("publisher loop error")
            self._stop.wait(settings.publish_poll_interval_s)


class InsightsWorker:
    """Fetches post results and raises performance alerts on its own thread, so a slow platform API
    can never delay a post that is due."""

    name = "insights"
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
        next_metrics = time.monotonic() + 120  # first results fetch shortly after start-up
        next_alerts = time.monotonic() + min(settings.alert_poll_interval_s, 10)
        next_accounts = time.monotonic() + 60  # connected accounts: once a day
        next_due = time.monotonic() + 30  # posts due in the next 2 hours: every 10 minutes
        next_comments = time.monotonic() + 90
        while not self._stop.is_set():
            heartbeat.beat(self.name)
            if time.monotonic() >= next_accounts:
                next_accounts = time.monotonic() + 24 * 3600
                try:
                    with heartbeat.busy(self.name), SessionLocal() as s:
                        from app.publishing.monitor import check_accounts
                        log.info("accounts checked: %s", check_accounts(s))
                except Exception:  # noqa: BLE001
                    log.exception("account check error")
            if time.monotonic() >= next_due:
                next_due = time.monotonic() + 600
                try:
                    with SessionLocal() as s:
                        from app.publishing.monitor import check_due_soon
                        check_due_soon(s)
                except Exception:  # noqa: BLE001
                    log.exception("due-soon check error")
            if settings.comments_poll_minutes > 0 and time.monotonic() >= next_comments:
                next_comments = time.monotonic() + settings.comments_poll_minutes * 60
                try:
                    with heartbeat.busy(self.name), SessionLocal() as s:
                        from app.comments import run_all
                        res = run_all(s)
                    if res.get("new"):
                        log.info("comments: %s", res)
                except Exception:  # noqa: BLE001
                    log.exception("comments check error")
            if settings.metrics_refresh_hours > 0 and time.monotonic() >= next_metrics:
                next_metrics = time.monotonic() + settings.metrics_refresh_hours * 3600
                try:
                    with heartbeat.busy(self.name):
                        log.info("metrics refreshed: %s", refresh_metrics())
                except Exception:  # noqa: BLE001
                    log.exception("metrics refresh error")
            if settings.alert_poll_interval_s > 0 and time.monotonic() >= next_alerts:
                next_alerts = time.monotonic() + settings.alert_poll_interval_s
                try:
                    with heartbeat.busy(self.name):
                        created = monitor_alerts()
                    if created:
                        log.info("smart alerts created: %s", created)
                except Exception:  # noqa: BLE001
                    log.exception("smart alert monitor error")
            self._stop.wait(self.tick_s)
