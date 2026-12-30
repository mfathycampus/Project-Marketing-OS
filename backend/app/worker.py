"""The background worker process: `python -m app.worker`.

Runs every background worker (designs, publishing, results, campaigns, autopilot, studio videos) outside the
web server, so heavy renders never slow the website and a crash in one does not take the other down.
On the server it is its own systemd service (marketing-os-worker); the web service then runs with
WORKER_ENABLED=false and WORKERS_EXTERNAL=true and checks the workers through their database heartbeats.
"""
import logging
import signal
import sys
import threading


def build_workers() -> list:
    from app.ai.worker import CampaignWorker
    from app.autopilot.worker import AutopilotWorker
    from app.designs.worker import DesignWorker
    from app.publishing.worker import InsightsWorker, PublishingWorker
    from app.studio.worker import StudioWorker

    return [DesignWorker(), PublishingWorker(), InsightsWorker(), CampaignWorker(), AutopilotWorker(), StudioWorker()]


def main() -> int:
    from app import observability

    logging.basicConfig(level=logging.INFO, format=observability.LOG_FORMAT, stream=sys.stdout)
    observability.install()
    from app.migrate import auto_migrate_if_sqlite

    # Data migrations (e.g. enabling a project autopilot) must apply even when
    # auto-deploy restarts only the worker service, not the web service.
    auto_migrate_if_sqlite()
    log = logging.getLogger("worker")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    workers = build_workers()
    for w in workers:
        w.start()
    log.info("worker process running: %s", ", ".join(w.name for w in workers))
    while not stop.wait(5):
        dead = [w.name for w in workers if w._thread is not None and not w._thread.is_alive()]
        if dead:  # let systemd restart the whole process cleanly
            log.error("worker thread(s) died: %s; exiting for a restart", dead)
            return 1
    log.info("stopping workers")
    for w in workers:
        w.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
