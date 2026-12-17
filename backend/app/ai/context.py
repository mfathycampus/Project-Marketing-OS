"""Context Engine: builds the minimal Claude context for a request.

V1 is structured retrieval (no embeddings). The result is split into a *stable*
part (brand identity, rules: cacheable) and a *volatile* part (request, relevant products).
"""
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import Project

MAX_PRODUCTS = 8


@dataclass
class ContextPackage:
    stable: str
    volatile: str


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items) if items else "-"


def build_campaign_context(session: Session, project: Project, brief: str) -> ContextPackage:
    brand = project.brand_profile
    audience = project.audience_profile
    stable_parts = [f"<project>{project.name}</project>"]
    if brand:
        stable_parts.append(
            "<brand>\n"
            f"name: {brand.name}\ndescription: {brand.description}\nmission: {brand.mission}\n"
            f"tone: {brand.tone}\nlanguage: {brand.language}\ndialect: {brand.dialect}\n</brand>"
        )
    if audience:
        stable_parts.append(
            "<audience>\n"
            f"demographics: {audience.demographics}\n"
            f"interests:\n{_bullets(audience.interests)}\n"
            f"pain_points:\n{_bullets(audience.pain_points)}\n"
            f"goals:\n{_bullets(audience.goals)}\n</audience>"
        )
    from app.content import voice

    charter = voice.get(project)
    if charter:
        stable_parts.append(voice.context_block(charter))
    rules = project.rules
    if rules:
        stable_parts.append(
            "<brand_rules>\n"
            + "\n".join(f"[{r.kind}] {r.text}" for r in rules)
            + "\n</brand_rules>"
        )

    from app.insights.lessons import lessons_text

    learned = lessons_text(project.id, session)
    if learned:
        stable_parts.append(learned)
    from sqlalchemy import select

    from app.insights.health import as_context as health_context
    from app.models import AutopilotSettings

    status = health_context(session.scalar(select(AutopilotSettings.health).where(
        AutopilotSettings.project_id == project.id)))
    if status:
        stable_parts.append(status)

    products = _rank_products(project, brief)[:MAX_PRODUCTS]
    volatile = ""
    if products:
        hide_price = bool(charter and charter.no_price)  # the owner's voice never repeats the price
        volatile = "<products>\n" + "\n".join(
            f"- {p.name}" + ("" if hide_price else f" | price: {p.price}")
            + f" | {p.description} | features: {', '.join(p.features)}"
            for p in products
        ) + "\n</products>"
    from app.voice_studio import notes_text

    spoken = notes_text(session, project.id)  # the owner's own answers in the voice studio
    if spoken:
        volatile = f"{volatile}\n\n{spoken}".strip()
    recent = recent_posts_text(session, project.id)
    if recent:
        volatile = f"{volatile}\n\n{recent}".strip()
    return ContextPackage(stable="\n\n".join(stable_parts), volatile=volatile)


def recent_posts_text(session: Session, project_id, days: int = 45, limit: int = 30) -> str:
    """What this brand posted lately, so a new campaign says something new: the same hook twice in a month reads
    as a bot. Headlines and video hooks, newest first, plus how often each template was used."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from app.models import ContentItem

    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    rows = session.scalars(select(ContentItem).where(ContentItem.project_id == project_id,
                                                     ContentItem.created_at >= since,
                                                     ContentItem.status != "archived")
                           .order_by(ContentItem.created_at.desc()).limit(limit)).all()
    if not rows:
        return ""
    lines, templates = [], {}
    for it in rows:
        hook = ((it.design or {}).get("video_scenes") or [""])[0].replace("*", "")
        opening = " ".join((it.caption or "").split())[:90]
        fmt = (it.design or {}).get("story_format")
        lines.append(f"- {it.headline}" + (f" | hook: {hook}" if hook else "") + (f" | format: {fmt}" if fmt else "")
                     + (f" | opens: {opening}" if opening else ""))
        key = (it.design or {}).get("template_key")
        if key:
            templates[key] = templates.get(key, 0) + 1
    used = ", ".join(f"{k}×{v}" for k, v in sorted(templates.items(), key=lambda kv: -kv[1]))
    return ("<recent_posts>\n" + "\n".join(lines) + (f"\ntemplates used: {used}" if used else "")
            + "\n</recent_posts>")


def _rank_products(project: Project, brief: str):
    """Products mentioned in the brief first, then the rest."""
    text = brief.lower()
    return sorted(project.products, key=lambda p: 0 if p.name.lower() in text else 1)
