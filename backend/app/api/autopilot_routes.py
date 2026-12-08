import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.provider import LLMProvider
from app.ai.schemas import Platform
from app.api.routes import get_llm
from app.autopilot import planner, service
from app.db import get_session, utcnow
from app.models import Campaign, CampaignJob, Project

router = APIRouter()


class AutopilotIn(BaseModel):
    enabled: bool = False
    posts_per_day: int = Field(default=1, ge=1, le=5)
    platforms: list[Platform] = Field(default_factory=lambda: ["instagram", "facebook"], min_length=1)
    horizon_days: int = Field(default=14, ge=3, le=30)
    batch_days: int = Field(default=7, ge=2, le=14)
    videos_per_week: int = Field(default=1, ge=0, le=14)
    post_times: list[str] = Field(default_factory=list, max_length=5)
    review_lead_days: int = Field(default=2, ge=0, le=7)
    guidance: str = Field(default="", max_length=2000)
    brake: Literal["auto", "off"] = "auto"  # slow down when nobody sees / engages with the posts
    format_mode: Literal["auto", "reels", "mixed"] = "auto"  # reels first: by results, always, or never

    @field_validator("post_times")
    @classmethod
    def _hhmm(cls, v: list[str]) -> list[str]:
        out = []
        for t in v:
            t = t.strip()
            try:
                h, m = (int(x) for x in t.split(":"))
                assert 0 <= h < 24 and 0 <= m < 60
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"وقت غير صالح: {t} (الصيغة HH:MM)") from exc
            out.append(f"{h:02d}:{m:02d}")
        return out


def _project(session: Session, pid: uuid.UUID) -> Project:
    p = session.get(Project, pid)
    if p is None:
        raise HTTPException(404, "project not found")
    return p


def _settings_out(cfg) -> dict:
    return {k: getattr(cfg, k) for k in AutopilotIn.model_fields} | {
        "last_run_at": cfg.last_run_at.isoformat() if cfg.last_run_at else None,
        "last_status": cfg.last_status, "last_error": cfg.last_error, "health": cfg.health or None}


def _state(session: Session, project: Project) -> dict:
    cfg = planner.get_settings(session, project.id)
    today = planner.project_today(project, utcnow())
    cov = service.braked_coverage(session, project, cfg, today)
    job = session.scalar(select(CampaignJob).where(CampaignJob.project_id == project.id,
                                                   CampaignJob.idempotency_key.like(f"{service.KEY_PREFIX}%"))
                         .order_by(CampaignJob.created_at.desc()).limit(1))
    last = session.scalar(select(Campaign).where(Campaign.project_id == project.id, Campaign.source == "autopilot")
                          .order_by(Campaign.created_at.desc()).limit(1))
    session.commit()  # the settings row is created on first visit
    return {"settings": _settings_out(cfg), "today": today.isoformat(), "coverage": cov,
            "summary": {"days": len(cov), "covered": sum(1 for r in cov if r["state"] in ("approved", "published")),
                        "pending_approval": sum(r["pending"] for r in cov),
                        "in_production": sum(r["in_production"] for r in cov),
                        "missing_days": sum(1 for r in cov if r["state"] == "missing"),
                        "rest_days": sum(1 for r in cov if r["state"] == "rest"),
                        "at_risk": [r["date"] for r in cov if r["at_risk"]]},
            "job": None if job is None else {"id": str(job.id), "status": job.status, "error": job.error,
                                             "created_at": job.created_at.isoformat() if job.created_at else None},
            "last_campaign": None if last is None else {"id": str(last.id), "name": last.name,
                                                        "start_date": last.start_date.isoformat() if last.start_date else None,
                                                        "why": last.autopilot or {}}}


@router.get("/projects/{project_id}/autopilot")
def get_autopilot(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    return _state(session, _project(session, project_id))


@router.put("/projects/{project_id}/autopilot")
def put_autopilot(project_id: uuid.UUID, body: AutopilotIn, session: Session = Depends(get_session, scope="function")):
    project = _project(session, project_id)
    cfg = planner.get_settings(session, project_id)
    for k, v in body.model_dump().items():
        setattr(cfg, k, v)
    if body.batch_days > body.horizon_days:
        cfg.batch_days = body.horizon_days
    session.commit()
    return _state(session, project)


@router.post("/projects/{project_id}/autopilot/run")
def run_autopilot(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function"), llm: LLMProvider = Depends(get_llm)):
    """Run one check now (otherwise it runs every few minutes). Generation itself is queued."""
    project = _project(session, project_id)
    if not planner.get_settings(session, project_id).enabled:
        raise HTTPException(409, "فعّل الطيار الآلي أولًا")
    report = service.tick(session, project_id, llm)
    return _state(session, project) | {"report": report}


@router.get("/projects/{project_id}/autopilot/preview")
def preview_plan(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """What the next generated campaign would be, without generating it."""
    project = _project(session, project_id)
    cfg = planner.get_settings(session, project_id)
    today = planner.project_today(project, utcnow())
    from app.insights.health import brake_cap

    braked = brake_cap(cfg.health, cfg.brake) is not None
    slots = planner.missing_slots(service.braked_coverage(session, project, cfg, today), cfg, today,
                                  per_day=1 if braked else None)
    if not slots:
        return {"slots": [], "plan": None}
    plan = planner.plan_campaign(session, project, cfg, slots, today, health=cfg.health)
    session.rollback()
    return {"slots": [d.isoformat() for d in slots], "plan": plan}
