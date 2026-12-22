"""Autopilot: keeps every day of the horizon covered.

One `tick` per project (the AutopilotWorker runs it every few minutes):
1. refresh the lessons when enough new results came in (the next campaign learns from them);
2. if a coming day has fewer posts than wanted, queue ONE campaign for the gap, planned from the results;
3. move generated content along: design it, then send it for approval (the only human step);
4. content still waiting for approval when its day has passed moves to the next free day, so no day is lost;
5. tell the person: what waits for approval, and which close day has nothing approved yet.
Approval schedules the post automatically (approve -> publishing.service.schedule_item).
"""
import logging
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import notify
from app.autopilot import planner
from app.content import service as content_service
from app.content.state_machine import ContentStatus as S, InvalidTransition
from app.db import utcnow
from app.models import (AutopilotSettings, Campaign, CampaignJob, ContentItem, ContentVariant, DesignJob, Lesson,
                        PerformanceAlert, Project)
from app.ai.schemas import CAPTION_LIMITS

log = logging.getLogger("autopilot")
KEY_PREFIX = "autopilot:"
MAX_JOBS_PER_DAY = 3  # cost guard: never more than this many generated campaigns per project per day
FAILURE_BACKOFF = timedelta(hours=1)
MAX_DESIGN_ATTEMPTS = 2
LESSON_EVERY = 3  # refresh lessons after this many new measured posts


def is_enabled(session: Session, project_id: uuid.UUID) -> bool:
    return bool(session.scalar(select(AutopilotSettings.enabled).where(AutopilotSettings.project_id == project_id)))


# ---------------------------------------------------------------- called by the campaign worker

def apply_slots(session: Session, job: CampaignJob, campaign: Campaign) -> None:
    """Runs inside the transaction that saves an autopilot campaign: put each post on its planned day and
    time, copy it to the other platforms, archive any extra post the model added."""
    meta = (job.request or {}).get("autopilot") or {}
    slots = meta.get("slots") or []
    campaign.source, campaign.autopilot = "autopilot", meta
    cfg = planner.get_settings(session, campaign.project_id)
    items = sorted(campaign.items, key=lambda i: i.day_offset)
    for k, item in enumerate(items):
        if k >= len(slots):
            content_service.move(session, item, S.ARCHIVED, "autopilot: more posts than free days")
            continue
        day = date.fromisoformat(slots[k]["date"])
        item.planned_date, item.planned_time = day, slots[k]["time"]
        item.day_offset = (day - campaign.start_date).days if campaign.start_date else item.day_offset
        have = {item.platform, *[v.platform for v in item.variants]}
        for platform in cfg.platforms:
            if platform not in have and len(item.caption) <= CAPTION_LIMITS.get(platform, 0):
                item.variants.append(ContentVariant(platform=platform, caption=item.caption))


# ---------------------------------------------------------------- the tick

def tick(session: Session, project_id: uuid.UUID, llm=None, now: datetime | None = None) -> dict:
    now = now or utcnow()
    project = session.get(Project, project_id)
    cfg = planner.get_settings(session, project_id)
    if project is None or project.status != "active" or not cfg.enabled:
        return {"enabled": False}
    today = planner.project_today(project, now)
    report: dict = {"enabled": True}
    from app import security
    actor = security.current.set(security.Principal(id=None, username="autopilot", role="admin", via="system")) \
        if security.current.get() is None else None
    try:
        report["lessons"] = _refresh_lessons(session, project, llm)
        report["designs_queued"], report["submitted"] = _advance(session, project, cfg)
        report["moved"] = _roll_forward(session, project, cfg, today)
        report["health"] = _check_health(session, project, cfg, today, llm)
        cov = braked_coverage(session, project, cfg, today)
        report["queued_campaign"] = _fill_gap(session, project, cfg, cov, today, now)
        cov = braked_coverage(session, project, cfg, today)
        report["notified"] = _notify(session, project, cfg, cov, today)
        cfg.last_error = None
        cfg.last_status = _status_line(report, cov, cfg)
    except Exception as exc:  # noqa: BLE001 - one project's failure must not stop the others
        session.rollback()
        cfg = planner.get_settings(session, project_id)
        log.exception("autopilot tick failed for %s", project_id)
        cfg.last_error, cfg.last_status = str(exc)[:2000], "فشل التشغيل الأخير"
        report["error"] = str(exc)
    finally:
        if actor is not None:
            security.current.reset(actor)
    cfg.last_run_at = now
    session.commit()
    return report


def _refresh_lessons(session: Session, project: Project, llm) -> bool:
    """New lessons when at least LESSON_EVERY more posts were measured since the last ones."""
    from app.insights.lessons import MIN_RESULTS, LessonsError
    from app.insights.metrics import project_lessons, project_results

    measured = sum(1 for r in project_results(session, project.id)
                   if r["metrics"] and any(r["metrics"].get(k) for k in ("views", "reach", "likes")))
    if measured < MIN_RESULTS:
        return False
    last = session.scalar(select(Lesson).where(Lesson.project_id == project.id).order_by(Lesson.created_at.desc()).limit(1))
    if last is not None and measured - last.based_on < LESSON_EVERY:
        return False
    if llm is None:
        from app.ai.provider import get_provider
        llm = get_provider()
    try:
        project_lessons(session, llm, project.id)
        return True
    except LessonsError as exc:
        log.warning("autopilot lessons skipped for %s: %s", project.id, exc)
        session.rollback()
        return False


def braked_coverage(session: Session, project: Project, cfg: AutopilotSettings, today: date) -> list[dict]:
    """The coverage with the performance brake applied: days left empty on purpose are marked as resting."""
    from app.insights.health import brake_cap

    return planner.apply_brake(planner.coverage(session, project, cfg, today), today, brake_cap(cfg.health, cfg.brake))


def _check_health(session: Session, project: Project, cfg: AutopilotSettings, today: date, llm) -> str:
    """Diagnose the recent results (absolute, not relative), tell the owner when the diagnosis changes, and write
    the weekly review once a week."""
    from app.ai.costs import BudgetExceeded, check_budget
    from app.insights import health, review

    h = health.diagnose(session, project.id, today)
    previous = (cfg.health or {}).get("state")
    cfg.health = h
    session.commit()
    if h["state"] != previous:
        if h["state"] in health.BAD:
            cap = health.brake_cap(h, cfg.brake)
            _alert(session, project, f"health:{h['state']}:{today.isoformat()}", "high", "performance_health",
                   f"الأداء: {h['label']}" + ("، توليد المحتوى متوقف" if cap == 0 else
                                             f"، النشر مخفّض إلى {cap} أسبوعيًا" if cap else ""),
                   h["reason"], " ".join(h["actions"]))
        elif h["state"] == "healthy" and previous in health.BAD:
            _alert(session, project, f"health:healthy:{today.isoformat()}", "info", "performance_recovered",
                   "تحسّن الأداء: عاد النشر إلى معدله الطبيعي", h["reason"], "")
    if h["state"] != "learning" and review.due(session, project.id, today):
        try:
            check_budget(session, project.id)
            if llm is None:
                from app.ai.provider import get_provider
                llm = get_provider()
            review.make(session, llm, project.id, h, today)
        except (review.ReviewError, BudgetExceeded) as exc:
            log.warning("weekly review skipped for %s: %s", project.id, exc)
            session.rollback()
    return h["state"]


def _auto_items(session: Session, project: Project, statuses: tuple) -> list[ContentItem]:
    return list(session.scalars(select(ContentItem).join(Campaign, Campaign.id == ContentItem.campaign_id).where(
        ContentItem.project_id == project.id, Campaign.source == "autopilot", ContentItem.status.in_(statuses))))


def _advance(session: Session, project: Project, cfg: AutopilotSettings | None = None) -> tuple[int, int]:
    """Design what was generated; send what is designed for approval."""
    from app.designs.factory import get_design_provider
    from app.designs.registry import DesignSpecError
    from app.designs.service import DesignService

    queued = 0
    todo = _auto_items(session, project, (S.AI_GENERATED.value,))
    if todo:
        svc = DesignService(session, get_design_provider(session))
        from app import voice_studio

        for item in todo:
            if voice_studio.needs_claude_voice(session, item):  # Muse synthesizes + attaches via the integration API
                _alert(session, project, f"claude-voice:{item.id}", "info", "claude_voice_needed",
                       f"فيديو بانتظار صوت Muse: «{item.headline[:60]}»",
                       "هيتولّد بصوت Muse ويركّب تلقائيًا، وبعدها يروح للاعتماد. مش مطلوب منك رفع أي صوت.",
                       "")
                continue
            if voice_studio.needs_voice(session, item):  # waits for the owner's recordings (voice studio)
                _alert(session, project, f"voice:{item.id}", "info", "voice_needed",
                       f"فيديو بانتظار صوتك: «{item.headline[:60]}»",
                       f"{len(voice_studio.missing(item))} سطور قصيرة تسجّلها، وبعدها يتصمم الفيديو ويروح للاعتماد.",
                       "افتح صفحة «صوتي» في المشروع وسجّل السطور.")
                continue
            failures = session.scalar(select(func.count()).select_from(DesignJob).where(
                DesignJob.content_item_id == item.id, DesignJob.status == "failed")) or 0
            if failures >= MAX_DESIGN_ATTEMPTS:
                continue  # shown on the autopilot page; a person retries it by hand
            try:
                svc.enqueue(item.id, force=failures > 0)
                queued += 1
            except DesignSpecError as exc:
                log.warning("autopilot cannot design %s: %s", item.id, exc)
    submitted = 0
    for item in _auto_items(session, project, (S.DESIGN_READY.value,)):
        try:
            content_service.submit_for_approval(session, item)
            submitted += 1
        except InvalidTransition:
            continue  # a video item whose video is not ready yet
    session.commit()
    _schedule_approved(session, project, cfg)
    return queued, submitted


def _schedule_approved(session: Session, project: Project, cfg: AutopilotSettings | None = None) -> int:
    """Approved posts from today on with no publication yet (scheduling was refused, e.g. an expired account,
    and the cause was fixed since) are scheduled again; a refusal is reported once per item.

    Two guards, both learned live on 2026-12-22:
    - a publication a person cancelled is a decision, not a gap: never recreate it (cancelling
      23–31 Dec was undone by the next tick because cancelled rows were ignored);
    - the performance brake caps how many posts a week the autopilot may schedule, not only
      how many it generates (approved daily posts were all rescheduled past the 3/week cap)."""
    from collections import defaultdict

    from app.insights.health import brake_cap
    from app.models import Publication
    from app.publishing.monitor import raise_alert
    from app.publishing.service import schedule_item_committed

    today = planner.project_today(project, utcnow())
    cap = brake_cap(cfg.health, cfg.brake) if cfg is not None else None
    items = session.scalars(select(ContentItem).where(
        ContentItem.project_id == project.id, ContentItem.status == S.APPROVED.value,
        ContentItem.planned_date >= today)
        .order_by(ContentItem.planned_date, ContentItem.planned_time)).all()
    pubs: dict = defaultdict(list)
    if items:
        for p in session.scalars(select(Publication).where(
                Publication.content_item_id.in_([i.id for i in items]))):
            pubs[p.content_item_id].append(p.status)
    week_live: dict[int, int] = defaultdict(int)  # live posts per 7-day block from tomorrow (planner's weeks)
    for item in items:
        if item.planned_date > today and any(s != "cancelled" for s in pubs.get(item.id, [])):
            week_live[((item.planned_date - today).days - 1) // 7] += 1
    done = 0
    for item in items:
        statuses = pubs.get(item.id, [])
        if any(s != "cancelled" for s in statuses):
            continue
        if "cancelled" in statuses:
            continue  # cancelled by hand: the autopilot does not undo a person's decision
        week = ((item.planned_date - today).days - 1) // 7 if item.planned_date > today else None
        if cap is not None and week is not None and week_live[week] >= cap:
            continue  # brake: this week already has its posts; leave the rest approved, unscheduled
        result = schedule_item_committed(session, item)
        done += len(result["created"])
        if result["created"] and week is not None:
            week_live[week] += 1
        if result["skipped"] and not result["created"]:
            raise_alert(session, project.id, f"schedule-blocked:{item.id}", "high", "schedule_blocked",
                        f"منشور معتمد لم يُجدول: «{item.headline[:40]}»",
                        "؛ ".join(x["reason"] for x in result["skipped"]),
                        "أصلح السبب (مثل إعادة ربط الحساب)؛ سيُجدول تلقائيًا في الفحص التالي.", link="autopilot")
    return done


def _roll_forward(session: Session, project: Project, cfg: AutopilotSettings, today: date) -> int:
    """Unapproved autopilot content whose day has passed moves to the next day without enough posts."""
    late = list(session.scalars(select(ContentItem).join(Campaign, Campaign.id == ContentItem.campaign_id).where(
        ContentItem.project_id == project.id, Campaign.source == "autopilot", ContentItem.planned_date < today,
        ContentItem.status.in_((S.PENDING_APPROVAL.value, *planner.IN_PRODUCTION))).order_by(ContentItem.planned_date)))
    if not late:
        return 0
    cov = braked_coverage(session, project, cfg, today + timedelta(days=1))
    free = [date.fromisoformat(r["date"]) for r in cov if r["state"] != "rest"
            for _ in range(max(0, cfg.posts_per_day - r["total"]))]
    moved = 0
    for item in late:
        if not free:
            break
        item.planned_date = free.pop(0)
        moved += 1
    session.commit()
    return moved


def _fill_gap(session: Session, project: Project, cfg: AutopilotSettings, cov: list[dict], today: date,
              now: datetime) -> str | None:
    from app.insights.health import brake_cap

    braked = brake_cap(cfg.health, cfg.brake) is not None
    slots = planner.missing_slots(cov, cfg, today, per_day=1 if braked else None)
    if not slots:
        return None
    jobs = session.scalars(select(CampaignJob).where(CampaignJob.project_id == project.id,
                                                     CampaignJob.idempotency_key.like(f"{KEY_PREFIX}%"))
                           .order_by(CampaignJob.created_at.desc())).all()
    if any(j.status in ("pending", "processing") for j in jobs):
        return None  # one at a time: the running one will change the coverage
    if jobs and jobs[0].status == "failed" and jobs[0].finished_at and _aware(jobs[0].finished_at) > now - FAILURE_BACKOFF:
        return None
    since = now - timedelta(days=1)
    if sum(1 for j in jobs if _aware(j.created_at) > since) >= MAX_JOBS_PER_DAY:
        cfg.last_status = "وصل الحد اليومي لتوليد الحملات؛ يُستأنف غدًا"
        return None
    from app.ai.costs import BudgetExceeded, check_budget
    try:
        check_budget(session, project.id)
    except BudgetExceeded:
        cfg.last_status = "وصلت تكلفة الذكاء الاصطناعي للسقف الشهري؛ التوليد متوقف حتى ترفع السقف أو يبدأ شهر جديد"
        return None
    plan = planner.plan_campaign(session, project, cfg, slots, today, health=cfg.health)
    key = f"{KEY_PREFIX}{project.id}:{slots[0].isoformat()}:{len(slots)}:{len(jobs)}"
    job = CampaignJob(project_id=project.id, idempotency_key=key,
                      request=plan["request"] | {"autopilot": plan["autopilot"]})
    session.add(job)
    session.commit()
    return str(job.id)


def _aware(dt: datetime) -> datetime:
    from datetime import timezone
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _alert(session: Session, project: Project, fingerprint: str, severity: str, type_: str, title: str,
           reason: str, action: str) -> bool:
    if session.scalar(select(PerformanceAlert.id).where(PerformanceAlert.project_id == project.id,
                                                        PerformanceAlert.fingerprint == fingerprint)):
        return False
    session.add(PerformanceAlert(project_id=project.id, fingerprint=fingerprint, severity=severity, type=type_,
                                 title=title, reason=reason, action=action, data={}))
    session.commit()
    notify.send(f"{project.name}: {title}\n{reason}\n{action}", link=f"/ui/#/p/{project.id}/autopilot")
    return True


def _notify(session: Session, project: Project, cfg: AutopilotSettings, cov: list[dict], today: date) -> int:
    sent = 0
    pending = sum(r["pending"] for r in cov)
    if pending != cfg.notified_pending:  # the count changed: the older "N waiting" notice is out of date
        for a in session.scalars(select(PerformanceAlert).where(
                PerformanceAlert.project_id == project.id, PerformanceAlert.type == "approval_needed",
                PerformanceAlert.read_at.is_(None))):
            a.read_at = utcnow()
    if pending and pending > cfg.notified_pending:
        first = next(r["date"] for r in cov if r["pending"])
        if _alert(session, project, f"approval:{today.isoformat()}:{pending}", "medium", "approval_needed",
                  f"{pending} منشور بانتظار اعتمادك",
                  f"أقرب منشور بانتظار الاعتماد يوم {first}.",
                  "افتح الطيار الآلي واعتمد أو ارفض؛ المعتمد يُجدول تلقائيًا."):
            sent += 1
    cfg.notified_pending = pending
    for r in cov:
        if r["state"] in ("approved", "published"):  # the gap was closed: retire its warning
            a = session.scalar(select(PerformanceAlert).where(PerformanceAlert.project_id == project.id,
                                                              PerformanceAlert.fingerprint == f"gap:{r['date']}",
                                                              PerformanceAlert.read_at.is_(None)))
            if a is not None:
                a.read_at = utcnow()
        if r["at_risk"] and date.fromisoformat(r["date"]) > today:
            if _alert(session, project, f"gap:{r['date']}", "high", "schedule_gap",
                      f"لا يوجد منشور معتمد ليوم {r['date']}",
                      {"missing": "لا يوجد محتوى لهذا اليوم بعد؛ الطيار الآلي يولّده الآن.",
                       "in_production": "المحتوى قيد التصميم.",
                       "awaiting_approval": "المحتوى جاهز وينتظر اعتمادك."}.get(r["state"], ""),
                      "اعتمد محتوى هذا اليوم قبل موعده حتى لا يمر بلا نشر."):
                sent += 1
    session.commit()
    return sent


def _status_line(report: dict, cov: list[dict], cfg: AutopilotSettings | None = None) -> str:
    from app.insights.health import brake_cap

    covered = sum(1 for r in cov if r["state"] in ("approved", "published"))
    waiting = sum(r["pending"] for r in cov)
    parts = [f"{covered} من {len(cov)} يومًا معتمد", f"{waiting} بانتظار الاعتماد"]
    cap = brake_cap(cfg.health, cfg.brake) if cfg is not None else None
    if cap == 0:
        parts.append(f"التوليد متوقف: {cfg.health.get('label', '')}")
    elif cap:
        parts.append(f"النشر مخفّض إلى {cap} أسبوعيًا ({cfg.health.get('label', '')})")
    if report.get("queued_campaign"):
        parts.append("تم طلب حملة جديدة لسد الفجوة")
    return "، ".join(parts)


def tick_all(llm=None) -> int:
    from app.db import SessionLocal

    with SessionLocal() as s:
        ids = s.scalars(select(AutopilotSettings.project_id).where(AutopilotSettings.enabled.is_(True))).all()
    for pid in ids:
        with SessionLocal() as s:
            tick(s, pid, llm)
    return len(ids)
