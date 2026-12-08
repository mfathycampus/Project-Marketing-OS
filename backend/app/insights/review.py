"""The weekly performance review: the numbers, the diagnosis and Claude's advice on content, format and the
project itself (offer, audience, page, paid boost), sent to the owner once a week.

Stored as a PerformanceAlert of type "weekly_review" (one per project and ISO week), so it shows with the other
alerts and is delivered through the usual notifications.
"""
import json
import logging
import uuid
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.provider import LLMProvider, LLMRequest
from app.db import utcnow

log = logging.getLogger(__name__)
PROMPT = Path(__file__).resolve().parents[1] / "ai" / "prompts" / "review.v1.md"
TYPE = "weekly_review"


class ReviewError(RuntimeError):
    pass


class ReviewOut(BaseModel):
    summary: str = Field(description="Two or three sentences in Arabic")
    root_cause: str = Field(default="", description="The single most likely reason, in Arabic")
    content: list[str] = Field(default_factory=list, description="Up to four changes to what the posts say")
    format: list[str] = Field(default_factory=list, description="Up to three changes to how it is presented")
    project: list[str] = Field(default_factory=list, description="Up to four changes outside the posts")
    next_week: str = Field(default="", description="What the coming week should look like")


def week_key(day: date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def _data(session: Session, project_id: uuid.UUID, health: dict) -> dict:
    from app.insights import experiments, lessons
    from app.insights.metrics import project_results, project_summary
    from app.models import Project

    project = session.get(Project, project_id)
    brand = project.brand_profile if project else None
    summary = project_summary(session, project_id)
    posts = []
    for r in project_results(session, project_id)[:20]:
        m = r["metrics"] or {}
        posts.append({"published": r["published_at"], "platform": r["platform"], "type": r["media_type"],
                      "headline": r["headline"], **{k: m[k] for k in ("reach", "views", "likes", "comments", "shares",
                                                                      "saves", "score") if m.get(k) is not None}})
    exp = experiments.report(session, project_id)
    last = lessons.latest(session, project_id)
    return {"brand": {"name": brand.name, "description": brand.description} if brand else {"name": project.name if project else ""},
            "diagnosis": {k: health.get(k) for k in ("state", "label", "reason", "posts", "measured", "avg_reach",
                                                     "engagement_rate", "interactions", "followers", "small_audience")},
            "totals": {k: summary.get(k) for k in ("published", "measured", "reach", "views", "engagement", "engagement_rate")},
            "posts": posts,
            "ab_winners": {dim: r["winner_label"] for dim, r in exp.items() if r.get("winner")},
            "earlier_lessons": last.data if last else None}


def make(session: Session, llm: LLMProvider, project_id: uuid.UUID, health: dict, today: date):
    """Write this week's review (replacing one made earlier the same week) and notify the owner."""
    from app import notify
    from app.models import PerformanceAlert, Project

    data = _data(session, project_id, health)
    req = LLMRequest(instructions=PROMPT.read_text(encoding="utf-8"), stable_context="",
                     user_message="<review>\n" + json.dumps(data, ensure_ascii=False, default=str) + "\n</review>",
                     output_model=ReviewOut)
    try:
        out = ReviewOut.model_validate(llm.generate_structured(req).data)
    except Exception as exc:  # noqa: BLE001
        raise ReviewError(f"تعذّر إعداد المراجعة الأسبوعية ({exc})") from exc
    review = {"summary": out.summary.strip(), "root_cause": out.root_cause.strip(),
              "content": [x.strip() for x in out.content if x.strip()][:4],
              "format": [x.strip() for x in out.format if x.strip()][:3],
              "project": [x.strip() for x in out.project if x.strip()][:4],
              "next_week": out.next_week.strip(), "week": week_key(today),
              "health": {k: health.get(k) for k in ("state", "label", "reason", "avg_reach", "engagement_rate",
                                                     "total_followers", "posts")}}
    fingerprint = f"{TYPE}:{review['week']}"
    row = session.scalar(select(PerformanceAlert).where(PerformanceAlert.project_id == project_id,
                                                        PerformanceAlert.fingerprint == fingerprint))
    if row is None:
        row = PerformanceAlert(project_id=project_id, fingerprint=fingerprint, type=TYPE)
        session.add(row)
    severity = "high" if health.get("state") in ("invisible", "unmeasured", "low_reach", "low_engagement") else "info"
    row.severity, row.title = severity, f"المراجعة الأسبوعية: {health.get('label', '')}"
    row.reason, row.action, row.data, row.read_at = review["summary"], review["next_week"], review, None
    row.detected_at = utcnow()
    session.commit()
    project = session.get(Project, project_id)
    if notify.enabled() and notify.send(f"{project.name if project else ''}: {row.title}\n{review['summary']}\n"
                                        f"{review['root_cause']}", link=f"/ui/#/p/{project_id}/results"):
        row.delivered_at = utcnow()
        session.commit()
    return row


def latest(session: Session, project_id: uuid.UUID) -> dict | None:
    from app.models import PerformanceAlert

    row = session.scalar(select(PerformanceAlert).where(PerformanceAlert.project_id == project_id,
                                                        PerformanceAlert.type == TYPE)
                         .order_by(PerformanceAlert.detected_at.desc()).limit(1))
    if row is None:
        return None
    return {"id": str(row.id), "created_at": row.detected_at.isoformat(), **(row.data or {})}


def due(session: Session, project_id: uuid.UUID, today: date) -> bool:
    from app.models import PerformanceAlert

    return session.scalar(select(PerformanceAlert.id).where(
        PerformanceAlert.project_id == project_id,
        PerformanceAlert.fingerprint == f"{TYPE}:{week_key(today)}")) is None
