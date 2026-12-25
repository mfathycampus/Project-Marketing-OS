"""Product features as content topics: every post (and above all every reel) shows one feature, in turn.

Why (Moeen, Dec 2026): the reels kept telling one story only («ارفع الفيديو ويطلع لك دليل مرقّم»), while the
product does much more (record-me, PDF/HTML/PowerPoint export, training/SCORM/cards, translation, privacy,
nightly batches, audio-only, infographics). One feature may catch one person, another feature someone else, so
each post gets its own feature from the brand's list, the least shown one first, and shows that feature's own
screens from the media library.

The owner's voice and convictions (app.content.voice) still frame every post: the conviction is the why, the
feature is what the post is about.
"""
from collections import Counter

from pydantic import BaseModel, Field

RECENT = 60  # posts looked at to know which features were shown lately


class FeatureTopic(BaseModel):
    title: str = Field(default="", max_length=80)  # «سجّلني»
    pitch: str = Field(default="", max_length=500)  # what it does, for whom, the moment it saves
    media_ids: list[str] = Field(default_factory=list, max_length=6)  # its screens / recordings in the media library
    enabled: bool = True


def get(project) -> list[FeatureTopic]:
    """The brand's features that take part in the rotation (switched on and named)."""
    brand = getattr(project, "brand_profile", None)
    rows = (getattr(brand, "feature_topics", None) or []) if brand else []
    out = []
    for r in rows if isinstance(rows, list) else []:
        try:
            t = FeatureTopic.model_validate(r)
        except ValueError:
            continue
        if t.enabled and t.title.strip():
            out.append(t)
    return out


def recent_usage(session, project_id) -> tuple[Counter, dict]:
    """How often each feature was the subject of the latest posts, and how recently (0 = newest post)."""
    from sqlalchemy import select

    from app.models import ContentItem

    rows = session.scalars(select(ContentItem.design).where(ContentItem.project_id == project_id,
                                                            ContentItem.status != "archived")
                           .order_by(ContentItem.created_at.desc()).limit(RECENT)).all()
    counts: Counter = Counter()
    last: dict = {}
    for n, design in enumerate(rows):
        f = (design or {}).get("feature")
        if isinstance(f, str) and f:
            counts[f] += 1
            last.setdefault(f, n)
    return counts, last


def assign(topics: list[FeatureTopic], n: int, counts: Counter | None = None, last: dict | None = None) -> list[FeatureTopic]:
    """One feature per post: never-shown features first, then the least shown, then the one shown longest ago;
    a campaign longer than the list starts the list again, so no feature repeats before all were shown."""
    if not topics or n <= 0:
        return []
    counts, last = counts or Counter(), last or {}
    order = sorted(range(len(topics)), key=lambda i: (counts.get(topics[i].title, 0),
                                                      -last.get(topics[i].title, 10 ** 6), i))
    return [topics[order[i % len(order)]] for i in range(n)]


def prompt_block(topics: list[FeatureTopic], allowed_ids: set[str] | None = None) -> str:
    """Told to the model once; each item's own feature is on its line in <item_formats>.
    `allowed_ids`: the project's active media ids — a screen put on hold (or deleted) since it was
    assigned to the feature is never offered to the model, exactly like the media library listing."""
    lines = []
    for t in topics:
        screens = [m for m in t.media_ids if allowed_ids is None or m in allowed_ids]
        lines.append(f"- {t.title}: {t.pitch}".rstrip(": ")
                     + (f" | screens: {', '.join(screens)}" if screens else ""))
    return ("<product_features>\nThe product does much more than one thing. Each item has ONE assigned feature "
            "(\"feature:\" on its line in <item_formats>): the item is about that feature only. Show it concretely: "
            "the moment it helps, what the person does, what they get. Do not drift back to the product's best-known "
            "use, and do not list other features in the same item. The conviction (when given) is only the owner's "
            "why behind it. For a video item, take video_media from the feature's own screens first (listed here); "
            "for an image item, its image_media_id when one fits.\n" + "\n".join(lines) + "\n</product_features>")


def item_line(topic: FeatureTopic) -> str:
    return f"feature: {topic.title}"


def apply_media(design: dict, topic: FeatureTopic, media_type: str, known: dict) -> dict:
    """Make the post show its feature's own screens: a reel with none of them gets them scene by scene; an image
    post with no picture gets the feature's first image. `known`: this project's media id -> kind."""
    screens = [m for m in topic.media_ids if m in known]
    if not screens:
        return design
    if media_type == "video":
        scenes = len(design.get("video_scenes") or []) or len(design.get("video_media") or []) or len(screens)
        current = list(design.get("video_media") or [])
        if not any(m in screens for m in current):
            current = [screens[i % len(screens)] for i in range(scenes)]
        else:  # keep the model's picks, fill its empty slots with the feature's screens
            spare = [m for m in screens if m not in current] or screens
            current = [m or spare[i % len(spare)] for i, m in enumerate(current)]
        return {**design, "video_media": current}
    fields = dict(design.get("fields") or {})
    images = [m for m in screens if known.get(m) == "image"]
    if images and not fields.get("image_media_id"):
        fields["image_media_id"] = images[0]
        return {**design, "fields": fields}
    return design
