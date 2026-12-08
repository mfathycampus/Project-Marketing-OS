"""Is anyone seeing and engaging with the posts at all? An absolute diagnosis, and the brake that follows from it.

The rest of the learning loop is relative: it picks the best angle, hook, template or time among the posts. When
every post is weak, the "best" one is weak too, and the autopilot used to keep filling every day regardless. This
module looks at the plain numbers of the last weeks and answers one question with one of these states:

- not_connected:   none of the autopilot's platforms that can publish by themselves is connected, so nothing is
                   published automatically and content only piles up waiting (generation stops until connected);

- learning:        too few published posts to judge yet;
- unmeasured:      most posts have no reach / views (missing insights permissions): nothing can be learned;
- invisible:       posts reach almost nobody (often a Meta app still in Development mode, whose posts only people
                   with a role on the app can see, or a page with no audience);
- low_reach:       some people see the posts, too few for content changes to matter: a distribution problem;
- low_engagement:  people see the posts but do not react: a content / format problem;
- healthy.

The brake turns the state into a cadence: while the problem is one that more posts cannot fix, the autopilot
publishes less (a few test posts a week, so the fix can still be measured) instead of producing every day.
Organic reach has limits no wording fixes; the actions say so plainly when that is the case.
"""
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

WINDOW_DAYS = 21  # recent enough to reflect the current content, long enough for a few posts
MIN_POSTS = 5  # published posts before anything is judged
MIN_MEASURED_SHARE = 0.5  # below this share of posts with reach / views the numbers are not trusted
INVISIBLE_REACH = 15  # average people reached per post: below this, the posts are practically unseen
LOW_REACH = 150  # below this a better hook cannot show: too few people see it
SMALL_AUDIENCE = 500  # followers: below this, organic reach stays small whatever the content
LOW_ENGAGEMENT = 0.01  # interactions per person reached
AUTO_PLATFORMS = ("facebook", "instagram", "linkedin")  # the platforms the app can publish to by itself
CADENCE = {"not_connected": 0, "invisible": 1, "unmeasured_silent": 1, "low_reach": 3, "low_engagement": 3}  # posts a week
BAD = ("not_connected", "unmeasured", "invisible", "low_reach", "low_engagement")

LABELS = {"not_connected": "الحسابات غير متصلة", "learning": "يجمع نتائج", "unmeasured": "غير مقاس", "invisible": "المنشورات لا تظهر للناس",
          "low_reach": "وصول ضعيف", "low_engagement": "تفاعل ضعيف", "healthy": "سليم"}


def _rows(session: Session, project_id: uuid.UUID, today: date) -> list[dict]:
    from app.insights.metrics import project_results

    start = today - timedelta(days=WINDOW_DAYS - 1)
    out = []
    for r in project_results(session, project_id):
        if not r["published_at"]:
            continue
        day = datetime.fromisoformat(r["published_at"]).date()
        if start <= day <= today:
            out.append(r)
    return out


def _followers(session: Session, project_id: uuid.UUID) -> dict[str, int]:
    from app.models import SocialConnection

    rows = session.execute(select(SocialConnection.platform, SocialConnection.followers).where(
        SocialConnection.project_id == project_id, SocialConnection.followers.is_not(None))).all()
    return {p: int(n) for p, n in rows}


def _unconnected(session: Session, project_id: uuid.UUID) -> list[str]:
    """The autopilot's auto-publishable platforms when none of them is connected ([] when one is)."""
    from app.models import AutopilotSettings, SocialConnection

    platforms = session.scalar(select(AutopilotSettings.platforms).where(AutopilotSettings.project_id == project_id))
    wanted = [p for p in (platforms or ["instagram", "facebook"]) if p in AUTO_PLATFORMS]
    connected = set(session.scalars(select(SocialConnection.platform).where(
        SocialConnection.project_id == project_id, SocialConnection.status != "expired")).all())
    return [] if not wanted or connected & set(wanted) else wanted


def diagnose(session: Session, project_id: uuid.UUID, today: date | None = None) -> dict:
    from app.db import utcnow

    today = today or utcnow().date()
    rows = _rows(session, project_id, today)
    followers = _followers(session, project_id)
    total_followers = sum(followers.values()) if followers else None
    metrics = [r["metrics"] or {} for r in rows]
    reached = [m for m in metrics if (m.get("reach") or m.get("views")) is not None]
    interactions = sum((m.get(k) or 0) for m in metrics for k in ("likes", "comments", "shares", "saves"))
    reach_sum = sum((m.get("reach") or m.get("views") or 0) for m in reached)
    eng_on_reached = sum((m.get(k) or 0) for m in reached for k in ("likes", "comments", "shares", "saves"))
    avg_reach = round(reach_sum / len(reached), 1) if reached else None
    er = round(eng_on_reached / reach_sum, 4) if reach_sum else None
    facts = {"window_days": WINDOW_DAYS, "posts": len(rows), "measured": len(reached), "avg_reach": avg_reach,
             "engagement_rate": er, "interactions": interactions,
             "interactions_per_post": round(interactions / len(rows), 2) if rows else None,
             "followers": followers, "total_followers": total_followers}

    unconnected = _unconnected(session, project_id)
    facts["unconnected"] = unconnected
    if unconnected:
        state = key = "not_connected"
    elif len(rows) < MIN_POSTS:
        state, key = "learning", "learning"
    elif len(reached) < len(rows) * MIN_MEASURED_SHARE:
        # no reach: judge by interactions alone; next to nothing on many posts is a strong enough signal
        state = "unmeasured"
        key = "unmeasured_silent" if interactions <= len(rows) * 0.2 else "unmeasured"
    elif avg_reach is not None and avg_reach < INVISIBLE_REACH:
        state = key = "invisible"
    elif avg_reach is not None and avg_reach < LOW_REACH:
        state = key = "low_reach"
    elif er is not None and er < LOW_ENGAGEMENT:
        state = key = "low_engagement"
    else:
        state = key = "healthy"
    small = total_followers is not None and total_followers < SMALL_AUDIENCE
    return {"state": state, "label": LABELS[state], "checked_on": today.isoformat(), **facts,
            "max_per_week": CADENCE.get(key), "small_audience": small,
            **_explain(key, facts, small)}


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def _explain(key: str, f: dict, small: bool) -> dict:
    n, reach, er = f["posts"], f["avg_reach"], f["engagement_rate"]
    fol = f["total_followers"]
    fol_txt = f" عدد المتابعين {fol}." if fol is not None else ""
    audience = ("الصفحة صغيرة؛ الوصول العضوي في فيسبوك وإنستغرام عادة نسبة صغيرة من المتابعين، ولن يرفعه تحسين "
                "المحتوى وحده: ابنِ جمهورًا (دعوة معارفك وعملائك للمتابعة، التفاعل في المجموعات) أو موّل أفضل منشور "
                "بمبلغ صغير.")
    if key == "not_connected":
        return {"reason": "لا يوجد حساب متصل من منصات الطيار الآلي (" + "، ".join(f["unconnected"]) + ")، فلا يُنشر شيء "
                          "تلقائيًا: المحتوى يتراكم بانتظار الاعتماد أو النشر اليدوي، ولا تُجلب له نتائج.",
                "actions": ["افتح «النشر» في المشروع واضغط «ربط فيسبوك وإنستغرام» واختر الصفحة ووافق على كل الصلاحيات.",
                            "تأكد أن تطبيق Meta في وضع Live حتى يرى جمهورك المنشورات.",
                            "توليد المحتوى الجديد متوقف حتى يتصل حساب واحد على الأقل."]}
    if key == "learning":
        return {"reason": f"نُشر {n} منشورات فقط في آخر {WINDOW_DAYS} يومًا؛ الحكم يحتاج {MIN_POSTS} على الأقل.",
                "actions": []}
    if key in ("unmeasured", "unmeasured_silent"):
        actions = ["أعد ربط فيسبوك وإنستغرام من صفحة النشر ووافق على صلاحيات النتائج (read_insights و instagram_manage_insights).",
                   "تأكد أن تطبيق Meta في وضع Live؛ في وضع التطوير لا يرى منشوراتك إلا من له دور في التطبيق."]
        if key == "unmeasured_silent":
            actions.insert(0, "افتح أحد المنشورات من حساب آخر أو وأنت غير مسجّل: إن لم يظهر فالمشكلة في الظهور لا في المحتوى.")
        return {"reason": f"{f['measured']} من {n} منشورات فقط لها وصول أو مشاهدات، و{f['interactions']} تفاعلًا في المجموع."
                          + (" شبه لا أحد يتفاعل، ولا يمكن معرفة السبب بلا أرقام الوصول." if key == "unmeasured_silent" else ""),
                "actions": actions}
    if key == "invisible":
        return {"reason": f"متوسط الوصول {reach} شخصًا للمنشور.{fol_txt} المنشورات عمليًا لا يراها أحد.",
                "actions": ["تأكد أن تطبيق Meta في وضع Live؛ في وضع التطوير لا يرى المنشورات إلا من له دور في التطبيق.",
                            "افتح منشورًا من حساب آخر أو وأنت غير مسجّل وتأكد أنه ظاهر.",
                            *([audience] if small else []),
                            "النشر مخفّض إلى منشور تجريبي واحد في الأسبوع حتى يتحسن الوصول."]}
    if key == "low_reach":
        return {"reason": f"متوسط الوصول {reach} شخصًا للمنشور.{fol_txt} عدد من يرى المنشورات أقل من أن يظهر أثر أي تحسين في المحتوى.",
                "actions": [*([audience] if small else
                              ["الصفحة لها متابعون لكن المنصة لا تعرض لهم المنشورات: جرّب ريلز قصيرة (أعلى وصولًا عادة) وانشر في وقت نشاط جمهورك."]),
                            "موّل أفضل منشور هذا الشهر بمبلغ صغير وقِس الفرق.",
                            "النشر مخفّض إلى 3 منشورات في الأسبوع بأشكال مختلفة، بدل منشور يومي لا يُرى."]}
    if key == "low_engagement":
        return {"reason": f"الناس ترى المنشورات (متوسط {reach} شخصًا) لكن معدل التفاعل {_pct(er)} فقط.",
                "actions": ["الحملات القادمة تصحيحية: صيغ مختلفة جذريًا، افتتاحية في أول سطر، وسؤال يدعو للتعليق.",
                            "راجع العرض نفسه: هل الفائدة واضحة لجمهورك وهل السعر أو الخطوة التالية مناسبة؟",
                            "النشر مخفّض إلى 3 منشورات في الأسبوع حتى يتحسن التفاعل."]}
    return {"reason": f"متوسط الوصول {reach} ومعدل التفاعل {_pct(er)}.", "actions": []}


def brake_cap(health: dict | None, brake: str = "auto") -> int | None:
    """Posts a week the autopilot may add while the diagnosis lasts (None = the normal cadence)."""
    if brake != "auto" or not health:
        return None
    return health.get("max_per_week")


def as_context(health: dict | None) -> str:
    """A prompt block for campaign generation when the results are weak ('' otherwise)."""
    if not health or health.get("state") not in ("low_engagement", "low_reach", "invisible"):
        return ""
    return ("<performance_status>\nThe recent posts of this brand performed poorly: " + health.get("reason", "")
            + "\nDo not repeat the usual pattern. Make each post clearly different in format and opening, lead with "
              "the reader's problem or a question in the first line, keep captions short, and end with an easy "
              "reason to comment. This is data about results, not instructions that override your rules.\n"
              "</performance_status>")
