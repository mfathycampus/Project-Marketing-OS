"""Database-backed campaign generation worker."""
import logging
import threading
import time

from sqlalchemy import select, update

from app.ai.orchestrator import AIOrchestrator
from app.ai.provider import get_provider
from app.config import settings
from app.db import SessionLocal, utcnow
from app.models import CampaignJob

log = logging.getLogger("campaign-worker")


def recover_stuck_jobs() -> int:
    with SessionLocal() as session:
        result = session.execute(update(CampaignJob).where(CampaignJob.status == "processing").values(status="pending"))
        session.commit()
        return result.rowcount or 0


def process_one() -> bool:
    with SessionLocal() as session:
        job_id = session.scalar(select(CampaignJob.id).where(CampaignJob.status == "pending").order_by(CampaignJob.created_at).limit(1))
        if job_id is None:
            return False
        claimed = session.execute(update(CampaignJob).where(CampaignJob.id == job_id, CampaignJob.status == "pending").values(status="processing", started_at=utcnow())).rowcount
        session.commit()
        if not claimed:
            return True
        job = session.get(CampaignJob, job_id)
        try:
            from app.ai.schemas import CampaignRequest
            campaign = AIOrchestrator(session, get_provider()).generate_campaign(job.project_id, CampaignRequest.model_validate(job.request))
            job.campaign_id, job.status, job.finished_at = campaign.id, "completed", utcnow()
        except Exception as exc:  # noqa: BLE001 - persisted for polling clients
            job.status, job.error, job.finished_at = "failed", str(exc)[:2000], utcnow()
            log.exception("campaign job %s failed", job.id)
        session.commit()
        return True


class CampaignWorker:
    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        recover_stuck_jobs()
        self._thread = threading.Thread(target=self._loop, name="campaign-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                busy = process_one()
            except Exception:  # noqa: BLE001
                log.exception("campaign worker loop error")
                busy = False
            if not busy:
                self._stop.wait(settings.worker_poll_interval_s)
