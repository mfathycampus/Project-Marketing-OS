"""Variety: a brand's feed should not read like one post published twenty times.

Three causes made every post look alike, and each has its counterweight here:
- the same picture won every time (the image and screen pickers scored the library the same way for every post):
  `media_usage` counts what the latest posts already used, so the pickers can prefer what has not been shown;
- every video told the same mini story (hook, problem, solution): `pick_formats` gives each new post its own
  story format, the ones the project used least lately first;
- the same sentences came back: `novelty_issues` finds repeated headlines, hooks and scene lines (within the new
  campaign and against the recent posts), so the model is asked once to rewrite them.
"""
import hashlib
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ContentItem

# (key, how the post is told) — shown to the model as the format each item must follow
STORY_FORMATS: list[tuple[str, str]] = [
    ("customer_story", "قصة عميل: موقف حقيقي بشخص ومكان وتفصيلة، ثم ما تغيّر عنده"),
    ("myth_fact", "خرافة وحقيقة: اعتقاد شائع خاطئ في المجال، ثم تصحيحه بدليل بسيط"),
    ("quick_tip", "نصيحة سريعة: فائدة واحدة قابلة للتطبيق اليوم، والمنتج يظهر كمساعد لا كبطل"),
    ("mistake", "غلطة شائعة: خطأ يقع فيه الجمهور، وتكلفته، وكيف يتجنبه"),
    ("behind_scenes", "من الكواليس: كيف نعمل أو كيف صُنع المنتج، بصوت صاحب العلامة"),
    ("question", "سؤال للجمهور: يفتح نقاشًا ويطلب رأيهم في التعليقات"),
    ("comparison", "مقارنة: الطريقة القديمة مقابل الطريقة الجديدة بتفاصيل ملموسة"),
    ("faq", "سؤال يتكرر من العملاء: الإجابة المباشرة عليه وما يطمئنهم"),
    ("day_in_life", "يوم في حياة العميل: لحظة محددة من يومه يظهر فيها الاحتياج"),
    ("checklist", "قائمة قصيرة: ثلاث علامات أو ثلاث أدوات أو ثلاثة أسئلة قبل القرار"),
    ("result", "نتيجة: رقم أو تحوّل من السياق فقط، وكيف حدث خطوة بخطوة"),
    ("offer", "عرض واضح: ماذا يحصل العميل، ولمن هو، وما الخطوة التالية"),
]
FORMAT_TEXT = dict(STORY_FORMATS)
RECENT_DAYS = 45
RECENT_LIMIT = 40


def _recent(session: Session, project_id, exclude=None, days: int = RECENT_DAYS,
            limit: int = RECENT_LIMIT) -> list[ContentItem]:
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    q = select(ContentItem).where(ContentItem.project_id == project_id, ContentItem.created_at >= since,
                                  ContentItem.status != "archived")
    if exclude is not None:
        q = q.where(ContentItem.id != exclude)
    return list(session.scalars(q.order_by(ContentItem.created_at.desc()).limit(limit)))


def media_usage(session: Session, project_id, exclude=None) -> Counter:
    """How many of the project's latest posts show each library item (picture or video screen)."""
    used: Counter = Counter()
    for it in _recent(session, project_id, exclude):
        d = it.design or {}
        ids = {(d.get("fields") or {}).get("image_media_id")} | set(d.get("video_media") or [])
        used.update(i for i in ids if i)
    return used


def pick_formats(session: Session, project_id, n: int, seed: str = "") -> list[str]:
    """One story format per new post: the least used lately first (ties in a per-campaign shuffled order),
    never the same one twice in a campaign until every format has been used once."""
    used = Counter((it.design or {}).get("story_format") for it in _recent(session, project_id))
    order = sorted(STORY_FORMATS, key=lambda f: (used.get(f[0], 0),
                                                 hashlib.sha256(f"{seed}:{f[0]}".encode()).hexdigest()))
    keys = [k for k, _ in order]
    proven = proven_formats(session, project_id)
    if proven:
        # learned from results: formats that beat the platform's usual come first in every campaign, and every
        # third post still tries the least used one, so a format that was never measured gets its chance
        explore = [k for k in keys if k not in proven]
        keys, p, e = [], list(proven), list(explore)
        while p or e:
            for src in ((p, p, e) if p else (e,)):
                if src:
                    keys.append(src.pop(0))
    return [keys[i % len(keys)] for i in range(n)]


def proven_formats(session: Session, project_id) -> list[str]:
    """Story formats with enough results that did better than the platform usually does, best first."""
    from app.insights.experiments import MIN_SAMPLES, report

    arms = report(session, project_id)["story_format"]["arms"]
    good = [a for a in arms if a["n"] >= MIN_SAMPLES and (a["lift"] or 0) >= 0.1]
    return [a["key"] for a in sorted(good, key=lambda a: -a["lift"])]


def _norm(text: str) -> str:
    from app.voice_studio import bank_key

    return bank_key(text)


def recent_phrases(session: Session, project_id, limit: int = 40) -> list[str]:
    """Scene lines the recent videos already said (the closing call-to-action excluded), newest first."""
    out, seen = [], set()
    for it in _recent(session, project_id):
        for line in (it.design or {}).get("video_scenes") or []:
            k = _norm(line)
            if k and k not in seen:
                seen.add(k)
                out.append(line.replace("*", ""))
                if len(out) >= limit:
                    return out
    return out


def novelty_issues(items, session: Session, project_id) -> list[str]:
    """Repeated headlines, hooks or scene lines in a generated campaign: inside it, and against the project's
    recent posts. `items` are the model's content items (headline + design.video_scenes)."""
    recent = _recent(session, project_id)
    old_heads = {_norm(it.headline) for it in recent}
    old_hooks = {_norm(((it.design or {}).get("video_scenes") or [""])[0]) for it in recent}
    old_lines = {_norm(x) for it in recent for x in (it.design or {}).get("video_scenes") or []}
    old_hooks.discard("")
    issues, heads, lines = [], Counter(), Counter()
    for i, it in enumerate(items, 1):
        h = _norm(it.headline)
        heads[h] += 1
        if h and h in old_heads:
            issues.append(f"item {i}: headline \"{it.headline}\" was already used in a recent post")
        scenes = list(it.design.video_scenes or [])
        if scenes and _norm(scenes[0]) in old_hooks:
            issues.append(f"item {i}: the video hook \"{scenes[0]}\" was already used in a recent post")
        repeated = [s for s in scenes[1:] if _norm(s) in old_lines]
        if len(repeated) >= 2:
            issues.append(f"item {i}: scenes {repeated} repeat recent videos word for word")
        lines.update({_norm(s) for s in scenes if _norm(s)})
    issues += [f"two items share the headline \"{h}\"" for h, c in heads.items() if h and c > 1]
    dup = [s for s, c in lines.items() if c > 1]
    if dup:
        issues.append(f"{len(dup)} scene line(s) are repeated across items of this campaign")
    return issues
