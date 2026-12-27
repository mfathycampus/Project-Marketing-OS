from typing import Annotated, Literal
import uuid
from datetime import date, datetime

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.content.topics import FeatureTopic
from app.content.voice import VoiceCharter

FieldKey = Annotated[str, StringConstraints(max_length=40)]
FieldText = Annotated[str, StringConstraints(max_length=300)]  # one line on a design (description is the longest)
SceneText = Annotated[str, StringConstraints(max_length=200)]  # one video scene / stat / comparison / search term
MediaId = Annotated[str, StringConstraints(max_length=40)]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class BrandProfileIn(BaseModel):
    name: str
    description: str = ""
    mission: str = ""
    tone: str = ""
    language: str = "ar"
    dialect: str = ""
    primary_color: str = Field(default="#0F766E", pattern="^#[0-9A-Fa-f]{6}$")
    secondary_color: str = Field(default="#F59E0B", pattern="^#[0-9A-Fa-f]{6}$")
    logo_media_id: str | None = Field(default=None, max_length=40)  # image from the media library
    logo_light_media_id: str | None = Field(default=None, max_length=40)  # white logo for dark backgrounds
    logo_position: Literal["top_left", "top_right", "bottom_left", "bottom_right"] = "top_right"
    video_style: Literal["auto", "clean", "cream", "tint", "sun", "modern", "calm", "energetic", "corporate"] = "auto"
    video_template: str = Field(default="classic", min_length=1, max_length=40)
    video_voice: Literal["auto", "off", "mine", "clone", "muse"] = "auto"  # off = music and on-screen text only; mine = my recordings
    website: str = Field(default="", max_length=120)
    offer: str = Field(default="", max_length=120)
    voice_charter: VoiceCharter = Field(default_factory=VoiceCharter)  # the owner's fixed voice (content.voice)
    feature_topics: list[FeatureTopic] = Field(default_factory=list, max_length=16)  # one per post (content.topics)

    @field_validator("video_template")
    @classmethod
    def known_video_template(cls, value: str) -> str:
        from app.video.templates.registry import valid_key

        if not valid_key(value):
            raise ValueError("قالب فيديو غير معروف")
        return value


class AudienceIn(BaseModel):
    demographics: str = ""
    interests: list[str] = []
    pain_points: list[str] = []
    goals: list[str] = []


class ProductIn(BaseModel):
    name: str
    description: str = ""
    price: str = ""
    features: list[str] = []


class ProductOut(ProductIn, ORM):
    id: uuid.UUID


class RuleIn(BaseModel):
    kind: str = Field(pattern="^(forbidden_word|must_do|must_not)$")
    text: str = Field(max_length=500)


class RuleOut(RuleIn, ORM):
    id: uuid.UUID


def _valid_timezone(v: str | None) -> str | None:
    """An unknown zone used to be stored and then break scheduling and the autopilot for that project."""
    if v is None:
        return v
    v = v.strip()
    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"منطقة زمنية غير معروفة: {v} (مثال صحيح: Asia/Riyadh)") from exc
    return v


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    timezone: str = Field(default="Asia/Riyadh", max_length=64)

    _tz = field_validator("timezone")(_valid_timezone)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = Field(default=None, max_length=64)

    _tz = field_validator("timezone")(_valid_timezone)


class ProjectOut(ORM):
    id: uuid.UUID
    name: str
    status: str
    timezone: str
    created_at: datetime


class VariantApi(ORM):
    id: uuid.UUID
    platform: str
    caption: str


class VariantsIn(BaseModel):
    platforms: list[str] = Field(min_length=1)
    use_ai: bool = True  # False: copy the original caption unchanged


class VariantPatch(BaseModel):
    caption: str


class ContentItemApi(ORM):
    id: uuid.UUID
    campaign_id: uuid.UUID
    platform: str
    day_offset: int
    planned_date: date | None = None
    planned_time: str | None = None
    headline: str
    caption: str
    cta: str
    design: dict
    media_type: str = "image"
    has_video: bool = False
    status: str
    variants: list[VariantApi] = []


class CampaignApi(ORM):
    id: uuid.UUID
    name: str
    objective: str
    strategy: str
    duration_days: int
    start_date: date | None = None
    items: list[ContentItemApi]


class CampaignSummary(ORM):
    id: uuid.UUID
    name: str
    objective: str
    source: str = "manual"
    start_date: date | None = None
    created_at: datetime


class ContentPatch(BaseModel):
    headline: str | None = Field(default=None, max_length=60)
    caption: str | None = Field(default=None, max_length=5000)  # the longest platform limit (Facebook)
    pinned_comment: str | None = Field(default=None, max_length=1000)  # mandatory first comment (design.pinned_comment)
    cta: str | None = Field(default=None, max_length=100)
    planned_date: date | None = None
    media_type: Literal["image", "video"] | None = None
    image_media_id: str | None = Field(default=None, max_length=40)
    video_scenes: list[SceneText] | None = Field(default=None, max_length=6)  # on-screen lines (stored in design)
    video_broll: list[SceneText] | None = Field(default=None, max_length=6)  # English Pexels search terms per scene
    video_media: list[MediaId] | None = Field(default=None, max_length=6)  # media-library id per scene ('' = none)
    video_stats: list[SceneText] | None = Field(default=None, max_length=6)  # "value|label" per scene ('' = none)
    video_compare: list[SceneText] | None = Field(default=None, max_length=6)  # "before|after" per scene ('' = none)
    look: Literal["paper", "cream", "tint", "sun", "frame", "classic"] | None = None  # the post's visual look
    fields: dict[FieldKey, FieldText] | None = Field(default=None, max_length=20)  # words on the design: description, price, label, before/after, steps
    template_key: Literal["offer_square", "quote_square", "announcement_story", "problem_solution_square",
                          "steps_square"] | None = None
    # this video's composition template; "" = follow the project's setting (brand profile)
    video_template: str | None = Field(default=None, max_length=40)

    @field_validator("video_template")
    @classmethod
    def known_post_video_template(cls, value: str | None) -> str | None:
        from app.video.templates.registry import valid_key

        if value and not valid_key(value):
            raise ValueError("قالب فيديو غير معروف")
        return value


class PreviewIn(ContentPatch):
    platform: str = "instagram_feed"  # which size to draw (designs.service.PLATFORM_SIZES)


class RejectIn(BaseModel):
    reason: str = ""


class CalendarItem(ContentItemApi):
    campaign_name: str = ""
