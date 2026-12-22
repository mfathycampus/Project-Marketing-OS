"""Structured output contract between Claude and the rest of the system."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Platform = Literal["instagram", "facebook", "tiktok", "linkedin", "x"]

CAPTION_LIMITS: dict[str, int] = {
    "instagram": 2200,
    "facebook": 5000,
    "tiktok": 2200,
    "linkedin": 3000,
    "x": 280,
}
HEADLINE_MAX = 60  # must fit design templates


class DesignFields(BaseModel):
    """Explicit (closed) fields: structured outputs require closed objects, not free-form dicts."""

    price: str = Field(default="", description="Price text exactly as listed in products, or empty")
    description: str = Field(default="", description="Short line for the design, max 140 chars, or empty")
    before: str = Field(default="", description="Problem state for problem_solution_square, max 70 chars")
    after: str = Field(default="", description="Improved state for problem_solution_square, max 70 chars")
    step_1: str = Field(default="", description="First step for steps_square, max 50 chars")
    step_2: str = Field(default="", description="Second step for steps_square, max 50 chars")
    step_3: str = Field(default="", description="Third step for steps_square, max 50 chars")
    image_media_id: str = Field(default="", description="Optional id of an IMAGE from <media_library> to show in this design (a product photo or app screen that fits the post); empty when none fits. Never invent ids")


class DesignSpec(BaseModel):
    """Internal design schema. Template mappers translate this to Canva/HTML fields."""

    template_key: str = Field(description="One of the allowed template keys")
    fields: DesignFields = Field(default_factory=DesignFields)
    video_scenes: list[str] = Field(
        default_factory=list,
        description="Only when media_type is video: 3-5 short on-screen lines (max 70 chars each) telling the "
                    "story in order. Scene 1 is the COMPLETE hook/promise (readable alone in the first second, "
                    "never a fragment). Scene 2 shows concrete proof (before/after or the result, quantified only "
                    "with numbers present in the context). Later scenes: one coherent idea each, no generic pain "
                    "question, no repeated claim. Do not repeat the cta; it is added as the last scene.")
    video_broll: list[str] = Field(
        default_factory=list,
        description="Only when media_type is video: one ENGLISH stock-footage search term (2-4 concrete visual words, "
                    "e.g. 'woman typing laptop office') per video scene, same order as video_scenes.")
    video_media: list[str] = Field(
        default_factory=list,
        description="Only when media_type is video and <media_library> is given: per video scene the id of the "
                    "library item (app screenshot/recording) that shows what the scene says, or an empty string.")
    video_stats: list[str] = Field(
        default_factory=list,
        description="Only when media_type is video: per video scene an animated statistic 'value|label' "
                    "(e.g. '5|ساعات توفرها أسبوعيًا') using ONLY numbers present in the context, or an empty string.")
    video_compare: list[str] = Field(
        default_factory=list,
        description="Only when media_type is video: per video scene a before/after contrast 'before|after' "
                    "(e.g. 'تفريغ يدوي لساعات|مستند جاهز في دقيقة') for the proof scene (scene 2 whenever a real "
                    "contrast exists in the context; quantify both sides only from context numbers), else empty.")

    @field_validator("fields", mode="before")
    @classmethod
    def _lowercase_keys(cls, v):
        return {str(k).lower(): val for k, val in v.items()} if isinstance(v, dict) else v


class ContentItemOut(BaseModel):
    type: Literal["social_post"] = "social_post"
    platform: Platform
    day_offset: int = Field(ge=0, description="Days after campaign start, 0-based")
    headline: str = Field(max_length=180, description="Draft headline; the system compacts it to the platform limit")
    caption: str
    cta: str = Field(max_length=100)
    media_type: Literal["image", "video"] = Field(
        default="image", description="video = short vertical reel (Reels/TikTok/Shorts); image = single designed post")
    design: DesignSpec
    hashtags: list[str] = Field(
        default_factory=list, max_length=8,
        description="3-5 hashtags (with #) people in the target market actually search: niche topic, local "
                    "(city / country), and at most one brand tag. Not inside the caption: added when publishing.")

    @model_validator(mode="after")
    def _caption_fits_platform(self) -> "ContentItemOut":
        limit = CAPTION_LIMITS[self.platform]
        if len(self.caption) > limit:
            raise ValueError(f"caption for {self.platform} exceeds {limit} chars")
        return self


class CampaignOut(BaseModel):
    name: str
    objective: str
    strategy: str = Field(description="Short strategy summary, 2-5 sentences")
    content_items: list[ContentItemOut] = Field(min_length=1)


VIDEO_SCENE_MAX = 70
VIDEO_SCENES_MAX = 6


class CampaignRequest(BaseModel):
    objective: str = Field(examples=["increase_orders"], min_length=1, max_length=60)
    duration_days: int = Field(default=7, ge=1, le=60)
    post_count: int = Field(default=5, ge=1, le=30)
    platforms: list[Platform] = Field(min_length=1)
    tone: str | None = Field(default=None, max_length=200)
    start_date: date | None = None  # defaults to today
    # free text from the user, e.g. "weekend offer targeting families in Riyadh". The ceiling leaves room for
    # the autopilot's brief (angle + guidance + top/weak/recent headlines) but stops pasted documents.
    brief: str = Field(default="", max_length=6000)
    video_count: int = Field(default=0, ge=0, le=30, description="How many of the posts should be short videos")


class AdaptedCaption(BaseModel):
    platform: Platform
    caption: str

    @model_validator(mode="after")
    def _fits(self) -> "AdaptedCaption":
        if len(self.caption) > CAPTION_LIMITS[self.platform]:
            raise ValueError(f"caption for {self.platform} exceeds {CAPTION_LIMITS[self.platform]} chars")
        return self


class AdaptOut(BaseModel):
    variants: list[AdaptedCaption] = Field(min_length=1)


COMMENT_REPLY_MAX = 400


class CommentReply(BaseModel):
    id: str
    kind: Literal["question", "praise", "complaint", "spam", "other"]
    reply: str = ""

    @model_validator(mode="after")
    def _fits(self) -> "CommentReply":
        if len(self.reply) > COMMENT_REPLY_MAX:
            raise ValueError(f"reply to {self.id} exceeds {COMMENT_REPLY_MAX} chars")
        if self.kind != "spam" and not self.reply.strip():
            raise ValueError(f"empty reply for {self.id}: only spam may stay without a reply")
        return self


class CommentRepliesOut(BaseModel):
    replies: list[CommentReply] = Field(min_length=1)
