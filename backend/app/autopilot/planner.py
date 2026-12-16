"""Autopilot planning: which days still need content, and what the next campaign should be, learned from results.

Everything here is deterministic (no LLM): it reads the calendar and the measured results and decides
- coverage: per day of the horizon, how many posts exist / are approved / are waiting for approval;
- slots: the missing (day, time) pairs the next campaign must fill;
- strategy: angle, objective, templates, video share and posting time, from what scored best so far,
  with a share of exploration so a new angle or time gets a fair chance to prove itself.
"""
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.content.angles import ANGLES
from app.content.state_machine import ContentStatus as S
from app.insights.lessons import score as engagement_score
from app.insights.metrics import project_results, project_summary
from app.models import AutopilotSettings, Campaign, ContentItem, Project, Publication

DEFAULT_TIMES = ["13:00", "17:00", "20:00"]  # candidate posting times (project time) while learning
MIN_SAMPLES = 3  # results needed before a time / angle / template counts as "measured"
INACTIVE = (S.REJECTED.value, S.ARCHIVED.value)
IN_PRODUCTION = (S.DRAFT.value, S.AI_GENERATED.value, S.DESIGN_PENDING.value, S.DESIGN_READY.value)

TEMPLATE_NAMES = {"offer_square": "عرض", "quote_square": "معرفة", "announcement_story": "ستوري",
                  "problem_solution_square": "مشكلة وحل", "steps_square": "خطوات"}


def get_settings(session: Session, project_id: uuid.UUID) -> AutopilotSettings:
    row = session.scalar(select(AutopilotSettings).where(AutopilotSettings.project_id == project_id))
    if row is None:
        row = AutopilotSettings(project_id=project_id, platforms=["instagram", "facebook"], post_times=[])
        session.add(row)
        session.flush()
    return row


def project_today(project: Project, now: datetime) -> date:
    return now.astimezone(ZoneInfo(project.timezone or "Asia/Riyadh")).date()


# ---------------------------------------------------------------- coverage

def coverage(session: Session, project: Project, cfg: AutopilotSettings, today: date) -> list[dict]:
    """One row per day from today to the end of the horizon."""
    end = today + timedelta(days=max(cfg.horizon_days, 1) - 1)
    items = session.scalars(select(ContentItem).where(
        ContentItem.project_id == project.id, ContentItem.planned_date >= today, ContentItem.planned_date <= end,
        ContentItem.status.notin_(INACTIVE)).order_by(ContentItem.planned_date, ContentItem.planned_time)).all()
    pubs = defaultdict(list)
    if items:
        for p in session.scalars(select(Publication).where(Publication.content_item_id.in_([i.id for i in items]))):
            pubs[p.content_item_id].append(p.status)
    by_day = defaultdict(list)
    for it in items:
        by_day[it.planned_date].append(it)
    rows = []
    for k in range((end - today).days + 1):
        day = today + timedelta(days=k)
        its = by_day.get(day, [])
        approved = sum(1 for i in its if i.status == S.APPROVED.value)
        pending = sum(1 for i in its if i.status == S.PENDING_APPROVAL.value)
        producing = sum(1 for i in its if i.status in IN_PRODUCTION)
        published = sum(1 for i in its if "published" in pubs.get(i.id, []))
        need = cfg.posts_per_day
        if approved >= need:
            state = "published" if published >= need else "approved"
        elif approved + pending >= need:
            state = "awaiting_approval"
        elif len(its) >= need:
            state = "in_production"
        else:
            state = "missing"
        at_risk = state != "approved" and state != "published" and k <= cfg.review_lead_days
        rows.append({"date": day.isoformat(), "state": state, "at_risk": at_risk, "total": len(its),
                     "approved": approved, "pending": pending, "in_production": producing, "published": published,
                     "items": [{"id": str(i.id), "campaign_id": str(i.campaign_id), "headline": i.headline,
                                "status": i.status, "platform": i.platform, "media_type": i.media_type,
                                "caption": i.caption, "cta": i.cta, "has_video": i.has_video,
                                "platforms": [i.platform, *[v.platform for v in i.variants]],
                                "template_key": (i.design or {}).get("template_key"),
                                "time": i.planned_time, "publications": pubs.get(i.id, []),
                                "rendered_at": (i.design or {}).get("rendered_at"),
                                "qa": (i.design or {}).get("qa"),
                                "hashtags": (i.design or {}).get("hashtags") or []} for i in its]})
    return rows


def rest_days(cov: list[dict], today: date, per_week: int | None) -> set[str]:
    """With the performance brake on (`per_week` posts a week), the days that stay empty on purpose: posts are
    spread evenly over each week from tomorrow, and a week that already has enough content gets nothing more."""
    if per_week is None:
        return set()
    per_week = min(per_week, 7)  # 0: every empty day rests (nothing can be published)
    allowed = {round(i * 7 / per_week) for i in range(per_week)}
    weeks: dict[int, int] = defaultdict(int)
    for row in cov:
        k = (date.fromisoformat(row["date"]) - today).days - 1
        if k >= 0:
            weeks[k // 7] += min(row["total"], 1)
    rest = set()
    for row in cov:
        k = (date.fromisoformat(row["date"]) - today).days - 1
        if k < 0 or row["total"]:
            continue
        if k % 7 not in allowed or weeks[k // 7] >= per_week:
            rest.add(row["date"])
        else:
            weeks[k // 7] += 1
    return rest


def apply_brake(cov: list[dict], today: date, per_week: int | None) -> list[dict]:
    """Mark the brake's empty days as resting: no content is generated for them and no gap warning is sent."""
    rest = rest_days(cov, today, per_week)
    for row in cov:
        if row["date"] in rest:
            row["state"], row["at_risk"] = "rest", False
    return cov


def missing_slots(cov: list[dict], cfg: AutopilotSettings, today: date, per_day: int | None = None) -> list[date]:
    """Missing posts from tomorrow on (today is too late to design and approve), one date per missing post,
    limited to one campaign's window starting at the first gap. Resting days (the brake) are skipped."""
    gaps: list[date] = []
    for row in cov:
        day = date.fromisoformat(row["date"])
        if day <= today or row["state"] == "rest":
            continue
        gaps += [day] * max(0, (per_day or cfg.posts_per_day) - row["total"])
    if not gaps:
        return []
    window_end = gaps[0] + timedelta(days=max(cfg.batch_days, 1) - 1)
    return [d for d in gaps if d <= window_end][:30]


# ---------------------------------------------------------------- learning from results

@dataclass
class Insight:
    measured: int = 0
    engagement_rate: float | None = None
    angle_scores: dict = field(default_factory=dict)  # angle -> (avg score, n)
    template_scores: dict = field(default_factory=dict)
    media_scores: dict = field(default_factory=dict)  # image / video
    media_reach: dict = field(default_factory=dict)  # image / video -> (avg people reached, n); zero reach counts
    time_scores: dict = field(default_factory=dict)  # "HH:MM" -> (avg, n)
    top_headlines: list = field(default_factory=list)
    weak_headlines: list = field(default_factory=list)
    recent_headlines: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"measured": self.measured, "engagement_rate": self.engagement_rate,
                "angle_scores": self.angle_scores, "template_scores": self.template_scores,
                "media_scores": self.media_scores, "media_reach": self.media_reach, "time_scores": self.time_scores,
                "top_headlines": self.top_headlines, "weak_headlines": self.weak_headlines}


def _avg(groups: dict[str, list[float]]) -> dict:
    return {k: (round(sum(v) / len(v), 2), len(v)) for k, v in groups.items() if v}


def insight(session: Session, project: Project, today: date) -> Insight:
    tz = ZoneInfo(project.timezone or "Asia/Riyadh")
    rows = project_results(session, project.id)
    summary = project_summary(session, project.id)
    angles, templates, media, times = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    reach = defaultdict(list)
    scored = []
    campaigns: dict[str, Campaign] = {}
    for r in rows:
        m = r["metrics"] or {}
        seen = m.get("reach") if m.get("reach") is not None else m.get("views")
        if seen is not None:
            # a post nobody saw has no engagement score (nothing to divide by), but its reach of 0 is the strongest
            # signal there is about its format: images reaching nobody while reels do
            reach[r.get("media_type") or "image"].append(float(seen))
        sc = engagement_score(m)
        if sc is None:
            continue
        pub = session.get(Publication, uuid.UUID(r["publication_id"]))
        item = session.get(ContentItem, pub.content_item_id) if pub else None
        if item is None:
            continue
        cid = str(item.campaign_id)
        if cid not in campaigns:
            campaigns[cid] = session.get(Campaign, item.campaign_id)
        angle = ((campaigns[cid].autopilot or {}) if campaigns[cid] else {}).get("angle")
        if angle:
            angles[angle].append(sc)
        templates[(item.design or {}).get("template_key", "")].append(sc)
        media[item.media_type].append(sc)
        when = pub.scheduled_at if pub.scheduled_at.tzinfo else pub.scheduled_at.replace(tzinfo=ZoneInfo("UTC"))
        times[when.astimezone(tz).strftime("%H:00")].append(sc)
        scored.append((sc, item.headline))
    templates.pop("", None)
    scored.sort(key=lambda x: x[0], reverse=True)
    recent = session.scalars(select(ContentItem.headline).where(
        ContentItem.project_id == project.id, ContentItem.planned_date >= today - timedelta(days=30))
        .order_by(ContentItem.planned_date.desc()).limit(12)).all()
    return Insight(measured=len(scored), engagement_rate=summary.get("engagement_rate"),
                   angle_scores=_avg(angles), template_scores=_avg(templates), media_scores=_avg(media),
                   media_reach=_avg(reach),
                   time_scores=_avg(times), top_headlines=[h for _, h in scored[:3]],
                   weak_headlines=[h for _, h in scored[-2:]] if len(scored) >= 6 else [],
                   recent_headlines=list(dict.fromkeys(recent)))


# ---------------------------------------------------------------- choosing the next campaign

def _measured(scores: dict) -> dict:
    return {k: v for k, v in scores.items() if v[1] >= MIN_SAMPLES}


def _angles(session: Session, project_id: uuid.UUID) -> list[tuple]:
    """Campaign angles this project may use: a price-led angle does not fit an owner voice that never repeats
    the price (app.content.voice)."""
    from app.content import voice
    from app.models import Project

    charter = voice.get(session.get(Project, project_id))
    return [a for a in ANGLES if not voice.blocks_angle(charter, a[0])]


def choose_angle(session: Session, project_id: uuid.UUID, ins: Insight) -> tuple[tuple, str]:
    """Exploit the best measured angle two batches out of three; explore the least used one otherwise.
    Never the same angle twice in a row."""
    autos = session.scalars(select(Campaign).where(Campaign.project_id == project_id, Campaign.source == "autopilot")
                            .order_by(Campaign.created_at)).all()
    used = defaultdict(int)
    for c in autos:
        used[(c.autopilot or {}).get("angle")] += 1
    last = (autos[-1].autopilot or {}).get("angle") if autos else None
    candidates = [a for a in _angles(session, project_id) if a[0] != last] or _angles(session, project_id)
    measured = {a: s for a, s in _measured(ins.angle_scores).items() if a != last}
    if measured and len(autos) % 3 != 2:
        best = max(measured, key=lambda a: measured[a][0])
        return next(a for a in candidates if a[0] == best), "exploit"
    return min(candidates, key=lambda a: used[a[0]]), "explore"


def choose_times(cfg: AutopilotSettings, ins: Insight, n: int) -> tuple[list[str], str]:
    """Fixed times when the user set them; otherwise the best measured hour for most posts and the other
    candidates in rotation for the rest (every third post), so the time keeps being tested."""
    if cfg.post_times:
        return [cfg.post_times[i % len(cfg.post_times)] for i in range(n)], "fixed"
    measured = {t: s for t, s in _measured(ins.time_scores).items() if t in DEFAULT_TIMES}
    if len(measured) >= 2:
        best = max(measured, key=lambda t: measured[t][0])
        others = [t for t in DEFAULT_TIMES if t != best]
        return [others[(i // 3) % len(others)] if i % 3 == 2 else best for i in range(n)], "learned"
    return [DEFAULT_TIMES[i % len(DEFAULT_TIMES)] for i in range(n)], "exploring"


VIDEO_LEAD = 2.0  # videos reaching this many times more people than images (or images reaching nobody): video-led
MEDIA_MIX_LABELS = {"auto": "تلقائي من النتائج", "video_first": "الفيديو أولًا", "video_only": "فيديو فقط",
                    "fixed": "حسب عدد الفيديوهات الأسبوعي"}


def video_reach_lead(ins: Insight) -> float | None:
    """How many times more people the videos (reels) reached than the images, once both are measured.
    inf when images reached nobody and videos did; None while either is not measured yet."""
    m = _measured(ins.media_reach)
    if "video" not in m or "image" not in m:
        return None
    video, image = m["video"][0], m["image"][0]
    if image <= 0:
        return float("inf") if video > 0 else None
    return video / image


def video_plan(cfg: AutopilotSettings, ins: Insight, posts: int, days: int) -> tuple[int, str]:
    """How many of the batch's posts are videos (reels), and why.

    - video_only: every post is a video.
    - video_first: every post is a video except one image a week (so images keep a small, measured share).
    - auto (default): from `videos_per_week`, then the results decide: when videos reach far more people than
      images (or images reach nobody) the batch becomes video-led like video_first; otherwise engagement per
      person reached nudges the share up or down.
    - fixed: exactly `videos_per_week`.
    """
    mix = getattr(cfg, "media_mix", None) or "auto"
    if posts <= 0:
        return 0, mix
    if mix == "video_only":
        return posts, "video_only"
    if mix == "video_first":
        return max(posts - max(1, days // 7), round(posts * 0.75)), "video_first"
    base = round(cfg.videos_per_week * days / 7)
    if cfg.videos_per_week > 0:
        base = max(base, 1)
    if mix == "fixed":
        return max(0, min(base, posts)), "fixed"
    lead = video_reach_lead(ins)
    if lead is not None and lead >= VIDEO_LEAD:
        return max(posts - max(1, days // 7), round(posts * 0.75)), "learned_video_reach"
    if lead is not None and lead >= 1.2:
        base = max(base + 1, round(posts / 2))
    m = _measured(ins.media_scores)
    if "video" in m and "image" in m and m["image"][0] > 0:
        ratio = m["video"][0] / m["image"][0]
        if ratio >= 1.2:
            base += 1
        elif ratio <= 0.8 and (lead is None or lead < 1.2):
            base = max(0, base - 1)
    return max(0, min(base, posts)), "learned" if (lead is not None or m) else "settings"


def choose_video_count(cfg: AutopilotSettings, ins: Insight, posts: int, days: int) -> int:
    return video_plan(cfg, ins, posts, days)[0]


def build_brief(angle: tuple, cfg: AutopilotSettings, ins: Insight, slots: list[date], start: date) -> str:
    offsets = sorted({(d - start).days for d in slots})
    per_day = {o: sum(1 for d in slots if (d - start).days == o) for o in offsets}
    lines = [angle[2]]
    if cfg.guidance.strip():
        lines.append(f"تعليمات ثابتة من صاحب العلامة: {cfg.guidance.strip()}")
    lines.append("وزّع المنشورات على هذه الأيام بالضبط (day_offset: عدد المنشورات): "
                 + "، ".join(f"{o}: {per_day[o]}" for o in offsets) + ".")
    m_tpl = _measured(ins.template_scores)
    if m_tpl:
        ranked = sorted(m_tpl, key=lambda k: m_tpl[k][0], reverse=True)
        lines.append("القوالب الأعلى أداءً حتى الآن: " + "، ".join(ranked[:2])
                     + ". استخدمها في معظم المنشورات مع تنويع واحد على الأقل.")
        if len(ranked) >= 3:
            lines.append(f"قلّل استخدام القالب الأضعف أداءً: {ranked[-1]}.")
    else:
        lines.append("نوّع القوالب بين المنشورات؛ لا تكرر نفس القالب في يومين متتاليين.")
    if ins.top_headlines:
        lines.append("أفضل الافتتاحيات أداءً (استلهم أسلوبها ولا تنسخها): " + " | ".join(ins.top_headlines))
    if ins.weak_headlines:
        lines.append("افتتاحيات ضعيفة الأداء (تجنّب أسلوبها): " + " | ".join(ins.weak_headlines))
    if ins.recent_headlines:
        lines.append("لا تكرر هذه العناوين الحديثة ولا أفكارها: " + " | ".join(ins.recent_headlines[:10]))
    return "\n".join(lines)


CORRECTIVE_STATES = ("low_engagement", "low_reach", "invisible")
# formats that ask for a reaction or travel further; the corrective campaign leans on them
CORRECTIVE_FORMATS = ["سؤال للجمهور يطلب رأيهم في التعليقات", "خرافة وحقيقة", "غلطة شائعة وتكلفتها",
                      "قصة عميل بموقف حقيقي", "قائمة قصيرة من ثلاث نقاط", "مقارنة قبل وبعد"]


def least_used_angle(session: Session, project_id: uuid.UUID) -> tuple:
    """The angle tried least so far (never the last one): what a corrective campaign starts from, since the
    "best" measured angle is only the best of weak results."""
    autos = session.scalars(select(Campaign).where(Campaign.project_id == project_id, Campaign.source == "autopilot")
                            .order_by(Campaign.created_at)).all()
    used = defaultdict(int)
    for c in autos:
        used[(c.autopilot or {}).get("angle")] += 1
    last = (autos[-1].autopilot or {}).get("angle") if autos else None
    candidates = [a for a in _angles(session, project_id) if a[0] != last] or _angles(session, project_id)
    return min(candidates, key=lambda a: used[a[0]])


def corrective_brief(health: dict, ins: Insight) -> str:
    lines = ["هذه حملة تصحيحية: نتائج المنشورات الأخيرة ضعيفة (" + health.get("reason", "") + ")",
             "لا تكرر نمط المنشورات السابقة. اجعل كل منشور بصيغة مختلفة جذريًا عن الآخر، من هذه الصيغ: "
             + "، ".join(CORRECTIVE_FORMATS) + ".",
             "السطر الأول وحده يجب أن يوقف التمرير: مشكلة القارئ أو سؤال مباشر في أقل من عشر كلمات، بلا مقدمات عن العلامة.",
             "النص قصير (ثلاثة أسطر تقريبًا)، وفي آخره سبب سهل للتعليق أو الحفظ أو المشاركة، لا أمر بالشراء فقط."]
    if ins.recent_headlines:
        lines.append("هذه عناوين المنشورات الأخيرة الضعيفة: ابتعد عن أسلوبها تمامًا: " + " | ".join(ins.recent_headlines[:6]))
    return "\n".join(lines)


def plan_campaign(session: Session, project: Project, cfg: AutopilotSettings, slots: list[date],
                  today: date, health: dict | None = None) -> dict:
    """The campaign request (for the campaign worker) plus the explanation stored on the campaign.
    With weak results (`health`), the campaign is corrective: a new angle, engagement first, and radically
    different formats instead of more of the same."""
    ins = insight(session, project, today)
    corrective = bool(health and health.get("state") in CORRECTIVE_STATES)
    if corrective:
        angle, angle_mode = least_used_angle(session, project.id), "corrective"
    else:
        angle, angle_mode = choose_angle(session, project.id, ins)
    start = min(slots)
    days = (max(slots) - start).days + 1
    times, time_mode = choose_times(cfg, ins, len(slots))
    objective = angle[3]
    if corrective or (ins.measured >= MIN_SAMPLES and ins.engagement_rate is not None and ins.engagement_rate < 0.02):
        objective = "engagement"  # reach without interaction: fix the hook before pushing sales
    brief = build_brief(angle, cfg, ins, slots, start)
    if corrective:
        brief = corrective_brief(health, ins) + "\n" + brief
    videos, video_mode = video_plan(cfg, ins, len(slots), days)
    if videos and videos >= len(slots) - max(1, days // 7):
        brief += ("\nمعظم منشورات هذه الحملة ريلز (فيديو قصير عمودي): لأنها تصل لعدد أكبر بكثير من الصور. "
                  "اجعل أول ثانيتين خطافًا بصريًا وكلاميًا يوقف التمرير، والفيديو قصيرًا (15-30 ثانية).")
    request = {"objective": objective, "duration_days": days, "post_count": len(slots),
               "platforms": list(cfg.platforms) or ["instagram"], "tone": angle[1], "start_date": start.isoformat(),
               "brief": brief, "video_count": videos}
    explanation = {"angle": angle[0], "angle_mode": angle_mode, "time_mode": time_mode, "objective": objective,
                   "videos": videos, "video_mode": video_mode,
                   "slots": [{"date": d.isoformat(), "time": t} for d, t in zip(sorted(slots), times)],
                   "insight": ins.as_dict(), "corrective": corrective,
                   "health": {k: (health or {}).get(k) for k in ("state", "label", "reason")} if health else None}
    return {"request": request, "autopilot": explanation}
