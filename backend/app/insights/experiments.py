"""A/B tests of the opening line (hook) and the call to action, across posts.

The platforms cannot show two versions of one organic post, so the test runs across posts: every new post gets a
hook style and a CTA style, the styles are spread evenly until each has results, and each post's score is compared
with what its platform usually gets (so an Instagram-heavy style does not "win" only because Instagram reaches
more people). A style is called the winner only when it has enough results and is very likely the best
(bootstrap probability >= 90%); then most new posts use it and the others keep a share, so a change in the audience
is still noticed.
"""
import hashlib
import random
import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

HOOK_STYLES: list[tuple[str, str, str]] = [  # key, Arabic label, what the model must write
    ("question", "سؤال مباشر", "the first line is a direct question the reader answers in their head"),
    ("number", "رقم", "the first line leads with a concrete number taken from the context (never an invented one)"),
    ("pain", "ألم العميل", "the first line names the reader's pain in their own words"),
    ("bold", "جملة جريئة", "the first line is a short bold statement that challenges a common belief"),
    ("story", "بداية قصة", "the first line opens a story: a person, a moment, a place"),
    ("curiosity", "فضول", "the first line opens a gap the reader wants closed (what, why, the one thing)"),
]
CTA_STYLES: list[tuple[str, str, str]] = [
    ("direct", "أمر مباشر", "a direct action verb: order, book, try (e.g. اطلب الآن)"),
    ("soft", "دعوة هادئة", "a low-pressure next step: learn more, see how (e.g. اعرف التفاصيل)"),
    ("question", "سؤال", "a question that invites a reply or a comment (e.g. جربتها قبل كده؟)"),
    ("value", "قيمة", "the benefit itself as the action (e.g. وفّر ساعتين النهارده)"),
]
DIMENSIONS = {"hook_style": HOOK_STYLES, "cta_style": CTA_STYLES}  # assigned here, per post


def _formats() -> list[tuple[str, str, str]]:
    from app.content.variety import STORY_FORMATS

    return [(k, text.split(":")[0].strip(), text) for k, text in STORY_FORMATS]


def _voice_dimensions() -> dict[str, list[tuple[str, str, str]]]:
    from app.content.voice import VOICE_CTA_STYLES, VOICE_HOOK_STYLES

    return {"hook_style": VOICE_HOOK_STYLES, "cta_style": VOICE_CTA_STYLES}


# a project with an owner voice charter (app.content.voice) tests only the openings and light CTAs he approved
VOICE_DIMENSIONS = _voice_dimensions()
# measured the same way but chosen by content.variety (every post of a campaign a different format)
MEASURED = {**DIMENSIONS, "story_format": _formats()}
LABELS = {k: {a: label for a, label, _ in arms} for k, arms in MEASURED.items()}
for _k, _arms in VOICE_DIMENSIONS.items():
    LABELS[_k].update({a: label for a, label, _ in _arms if a not in LABELS[_k]})
GUIDE = {k: {a: guide for a, _, guide in arms} for k, arms in DIMENSIONS.items()}
VOICE_GUIDE = {k: {a: guide for a, _, guide in arms} for k, arms in VOICE_DIMENSIONS.items()}


def _has_voice(session: Session, project_id: uuid.UUID) -> bool:
    from app.content import voice
    from app.models import Project

    project = session.get(Project, project_id)
    return project is not None and voice.get(project) is not None


def dimensions_for(session: Session, project_id: uuid.UUID) -> dict[str, list[tuple[str, str, str]]]:
    return VOICE_DIMENSIONS if _has_voice(session, project_id) else DIMENSIONS
MIN_SAMPLES = 3  # results per style before it can be compared
WIN_PROBABILITY = 0.9
EXPLOIT_SHARE = 2 / 3  # with a winner: two posts in three use it, the rest keep testing


def _samples(session: Session, project_id: uuid.UUID) -> dict[str, dict[str, list[float]]]:
    """Per dimension and style: each measured publication's score relative to its platform's average score."""
    from app.insights.lessons import score
    from app.models import ContentItem, PostMetric, Publication

    rows = session.execute(
        select(Publication.platform, ContentItem.design, PostMetric)
        .join(ContentItem, ContentItem.id == Publication.content_item_id)
        .join(PostMetric, PostMetric.publication_id == Publication.id)
        .where(Publication.project_id == project_id, Publication.status == "published")).all()
    scored = []
    for platform, design, m in rows:
        s = score({k: getattr(m, k, None) for k in ("reach", "views", "likes", "comments", "shares", "saves")})
        if s is not None:
            scored.append((platform, design or {}, s))
    by_platform: dict[str, list[float]] = defaultdict(list)
    for platform, _, s in scored:
        by_platform[platform].append(s)
    base = {p: sum(v) / len(v) for p, v in by_platform.items()}
    out: dict[str, dict[str, list[float]]] = {k: defaultdict(list) for k in MEASURED}
    for platform, design, s in scored:
        relative = s / base[platform] if base[platform] else 1.0
        for dim in MEASURED:
            arm = design.get(dim)
            if arm in LABELS[dim]:
                out[dim][arm].append(relative)
    return out


def _p_best(samples: dict[str, list[float]], seed: str, rounds: int = 2000) -> dict[str, float]:
    """How often each style comes out on top when its results are resampled (bootstrap): a plain, dependency-free
    estimate of the chance it really is the best, not luck of a few posts."""
    arms = [a for a, v in samples.items() if len(v) >= MIN_SAMPLES]
    if len(arms) < 2:
        return {}
    rng = random.Random(seed)
    wins = dict.fromkeys(arms, 0.0)
    for _ in range(rounds):
        means = {a: sum(rng.choice(samples[a]) for _ in samples[a]) / len(samples[a]) for a in arms}
        top = max(means.values())
        tied = [a for a, m in means.items() if top - m <= 1e-9]  # equal results share the round: no false winner
        for a in tied:
            wins[a] += 1 / len(tied)
    return {a: round(w / rounds, 3) for a, w in wins.items()}


def report(session: Session, project_id: uuid.UUID) -> dict:
    """Per dimension: each style's results (n, average vs the platform's usual), its chance of being the best,
    and the winner when there is one."""
    data = _samples(session, project_id)
    out = {}
    for dim, arms in {**MEASURED, **dimensions_for(session, project_id)}.items():
        samples = data[dim]
        p_best = _p_best(samples, seed=f"{project_id}:{dim}")
        rows = []
        for key, label, _ in arms:
            v = samples.get(key, [])
            rows.append({"key": key, "label": label, "n": len(v),
                         "lift": round(sum(v) / len(v) - 1, 3) if v else None,  # +0.25 = 25% above the usual
                         "p_best": p_best.get(key)})
        winner = max(p_best, key=p_best.get) if p_best else None
        if winner and p_best[winner] < WIN_PROBABILITY:
            winner = None
        need = sum(max(0, MIN_SAMPLES - r["n"]) for r in rows)
        out[dim] = {"arms": rows, "winner": winner, "winner_label": LABELS[dim].get(winner or ""),
                    "measured": sum(r["n"] for r in rows), "needed_for_all": need}
    return out


def assign(session: Session, project_id: uuid.UUID, n: int, seed: str = "") -> list[dict]:
    """A hook style and a CTA style for each of `n` new posts. Without a winner: the least-tested styles first, so
    every style collects results. With one: about two posts in three use it, the others keep being tested."""
    from app.models import ContentItem

    dims = dimensions_for(session, project_id)
    used = {dim: defaultdict(int) for dim in dims}
    for (design,) in session.execute(select(ContentItem.design).where(ContentItem.project_id == project_id,
                                                                     ContentItem.status != "archived")):
        for dim in dims:
            arm = (design or {}).get(dim)
            if arm:
                used[dim][arm] += 1
    rep = report(session, project_id)
    plans: list[dict] = [{} for _ in range(n)]
    for dim, arms in dims.items():
        keys = [k for k, _, _ in arms]
        winner = rep[dim]["winner"] if rep[dim]["winner"] in keys else None
        tie = lambda k: hashlib.sha256(f"{seed}:{dim}:{k}".encode()).hexdigest()  # noqa: E731
        challengers = sorted((k for k in keys if k != winner), key=lambda k: (used[dim][k], tie(k)))
        exploit_every = round(1 / (1 - EXPLOIT_SHARE))  # 3: posts 1 and 2 of every 3 get the winner
        c = 0
        for i in range(n):
            if winner and i % exploit_every != exploit_every - 1:
                plans[i][dim] = winner
            else:
                plans[i][dim] = challengers[c % len(challengers)]
                used[dim][plans[i][dim]] += 1
                c += 1
    return plans


def prompt_line(plan: dict, voice: bool = False) -> str:
    def guide(dim: str) -> str:
        first, second = (VOICE_GUIDE, GUIDE) if voice else (GUIDE, VOICE_GUIDE)
        return first[dim].get(plan[dim]) or second[dim][plan[dim]]

    return f"hook: {guide('hook_style')}; cta: {guide('cta_style')}"
