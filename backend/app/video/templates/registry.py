"""One source of truth for video-template keys and settings-page labels."""
from __future__ import annotations

from app.video.templates.base import TemplateInfo, VideoTemplate
from app.video.templates.claude_creator import TEMPLATE as CLAUDE_CREATOR
from app.video.templates.editorial_premium import TEMPLATE as EDITORIAL_PREMIUM
from app.video.templates.illustrated_story import TEMPLATE as ILLUSTRATED_STORY
from app.video.templates.product_showcase import TEMPLATE as PRODUCT_SHOWCASE

CLASSIC = TemplateInfo("classic", "الحالي", "القالب الحالي؛ يحافظ على شكل الفيديوهات المعتاد.")
TEMPLATES: dict[str, VideoTemplate] = {
    CLAUDE_CREATOR.key: CLAUDE_CREATOR,
    ILLUSTRATED_STORY.key: ILLUSTRATED_STORY,
    PRODUCT_SHOWCASE.key: PRODUCT_SHOWCASE,
    EDITORIAL_PREMIUM.key: EDITORIAL_PREMIUM,
}
INFO: dict[str, TemplateInfo] = {"classic": CLASSIC, **{key: item.info for key, item in TEMPLATES.items()}}


def resolve(key: str | None) -> VideoTemplate | None:
    """Unknown or absent values safely take the unchanged renderer path."""
    return TEMPLATES.get(key or "")


def valid_key(key: str | None) -> bool:
    return (key or "classic") in INFO


def options() -> list[dict[str, str]]:
    return [{"key": item.key, "label": item.label, "description": item.description}
            for item in INFO.values()]
