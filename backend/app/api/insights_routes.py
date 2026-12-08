"""Results of published content + the lessons Claude draws from them (the learning loop)."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.provider import LLMProvider
from app.api.routes import get_llm
from app.db import get_session
from app.insights import alerts, lessons, metrics
from app.models import Project, Publication

router = APIRouter()


class MetricsIn(BaseModel):
    views: int | None = Field(default=None, ge=0)
    reach: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    saves: int | None = Field(default=None, ge=0)
    clicks: int | None = Field(default=None, ge=0)
    avg_watch_s: float | None = Field(default=None, ge=0)
    completion: float | None = Field(default=None, ge=0, le=1)


def _project(session: Session, pid: uuid.UUID) -> Project:
    p = session.get(Project, pid)
    if p is None:
        raise HTTPException(404, "project not found")
    return p


@router.get("/projects/{project_id}/results")
def results(project_id: uuid.UUID, campaign_id: uuid.UUID | None = None,
            platform: str | None = Query(default=None, max_length=20),
            start: date | None = None, end: date | None = None,
            session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    filters = {"campaign_id": campaign_id, "platform": platform, "start": start, "end": end}
    alerts.sync_project(session, project_id)
    return {"results": metrics.project_results(session, project_id, **filters),
            "summary": metrics.project_summary(session, project_id, **filters),
            "alerts": alerts.list_alerts(session, project_id),
            "lessons": lessons.out(lessons.latest(session, project_id))}


@router.get("/projects/{project_id}/experiments")
def experiments_report(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """A/B tests of the hook and the call to action: each style's results and the winner when there is one."""
    from app.insights import experiments

    _project(session, project_id)
    return experiments.report(session, project_id)


@router.get("/projects/{project_id}/alerts")
def list_project_alerts(project_id: uuid.UUID, unread_only: bool = False, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    alerts.sync_project(session, project_id)
    return alerts.list_alerts(session, project_id, unread_only)


@router.post("/projects/{project_id}/alerts/{alert_id}/read")
def read_project_alert(project_id: uuid.UUID, alert_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    try:
        return alerts.mark_read(session, project_id, alert_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/projects/{project_id}/results/refresh")
def refresh(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    return metrics.refresh(session, project_id)


@router.put("/publications/{pub_id}/metrics")
def set_metrics(pub_id: uuid.UUID, body: MetricsIn, session: Session = Depends(get_session, scope="function")):
    pub = session.get(Publication, pub_id)
    if pub is None:
        raise HTTPException(404, "publication not found")
    try:
        return metrics.as_dict(metrics.save_manual(session, pub, body.model_dump(exclude_unset=True)))
    except metrics.MetricsError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/projects/{project_id}/lessons")
def make_lessons(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function"), llm: LLMProvider = Depends(get_llm)):
    _project(session, project_id)
    try:
        return metrics.project_lessons(session, llm, project_id)
    except lessons.LessonsError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/projects/{project_id}/health")
def project_health(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Is anyone seeing and engaging with the posts? The diagnosis, what to do, the brake and the weekly review."""
    from app.autopilot.planner import get_settings
    from app.insights import health, review

    _project(session, project_id)
    cfg = get_settings(session, project_id)
    h = health.diagnose(session, project_id)
    session.commit()
    return {"health": h, "brake": cfg.brake, "autopilot": cfg.enabled,
            "cap": health.brake_cap(h, cfg.brake) if cfg.enabled else None,
            "review": review.latest(session, project_id)}


@router.post("/projects/{project_id}/review")
def make_review(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function"),
                llm: LLMProvider = Depends(get_llm)):
    """Write this week's performance review now (otherwise the autopilot writes it once a week)."""
    from app.ai.costs import BudgetExceeded, check_budget
    from app.db import utcnow
    from app.insights import health, review

    _project(session, project_id)
    h = health.diagnose(session, project_id)
    try:
        check_budget(session, project_id)
        review.make(session, llm, project_id, h, utcnow().date())
    except (review.ReviewError, BudgetExceeded) as exc:
        raise HTTPException(422, str(exc)) from exc
    return review.latest(session, project_id)

