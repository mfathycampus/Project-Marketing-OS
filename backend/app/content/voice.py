"""The owner's voice charter: one fixed voice for every post of a project, whatever the campaign is about.

The rule (Moeen, Dec 2026): «صوت ثابت، بداية متغيّرة، ونهاية واحدة واضحة».
- The voice never changes: first person, from what the owner lived and built, in his light direct dialect.
- The first sentence does change: a situation, a question, a number or a confession, never the same opening
  formula every time (repeating the promise helps memory; repeating the opening is what bores people).
- Exactly one light call to action that fits the post's goal (try, message, save, share), no sales pressure.
- Every post is built on one of the owner's convictions, and (by default) never repeats the price.

Campaigns (price, feature, launch) change; the voice does not.
"""
import re

from pydantic import BaseModel, Field

# hook styles for a project with a charter: the openings the owner approved (also measured as A/B arms)
VOICE_HOOK_STYLES: list[tuple[str, str, str]] = [
    ("situation", "موقف", "the first line drops the reader into a real moment the owner lived or saw (a person, a "
                          "place, a time), told in the first person"),
    ("question", "سؤال مباشر", "the first line is a direct question the reader answers in their head"),
    ("number", "رقم", "the first line leads with a concrete number the owner really lived and said in the context "
                      "(e.g. hours lost on one guide); never an invented one"),
    ("confession", "اعتراف", "the first line is an honest first-person confession: a mistake, a frustration or "
                             "something the owner used to do wrong"),
]
# calls to action for a project with a charter: one light step, chosen by the post's goal, never a sales push
VOICE_CTA_STYLES: list[tuple[str, str, str]] = [
    ("try", "جرّب", "a light invitation to try it once, no pressure, no price (e.g. جرّبه على مهمة وحدة)"),
    ("message", "راسلني", "invite the reader to send the owner a message (e.g. ابعث لي رسالة وأوريك)"),
    ("save", "احفظ", "ask the reader to save the post for later (e.g. احفظ المنشور لين تحتاجه)"),
    ("share", "شارك", "ask the reader to share it with one person it would help (e.g. شاركه مع مسؤول تدريب تعرفه)"),
]

PRICE_PATTERN = re.compile(
    r"(\d[\d.,٠-٩]*\s*(ريال|ر\.?\s?س|sar|usd|\$|دولار|جنيه|درهم))|((ريال|sar|\$)\s*\d)|"
    r"(\bسعر|بسعر|السعر|خصم|عرض محدود|اشتراك ب|ادفع|اطلب الآن)",
    re.IGNORECASE,
)


class Conviction(BaseModel):
    title: str = Field(default="", max_length=120)  # first person, e.g. «بنيت معين لأن وقتي كان يضيع»
    story: str = Field(default="", max_length=800)  # the lived moments behind it (what he saw, tried, built)


class VoiceCharter(BaseModel):
    enabled: bool = False
    rule: str = Field(default="صوت ثابت، بداية متغيّرة، ونهاية واحدة واضحة", max_length=300)
    persona: str = Field(default="", max_length=400)  # who speaks: e.g. «أنا محمد، بنيت معين بنفسي»
    convictions: list[Conviction] = Field(default_factory=list, max_length=5)
    no_price: bool = True  # never repeat the price or push a sale
    # the standing call to action (Moeen, Dec 2026): one fixed closing line on every post on the four
    # «تجربة» platforms (Facebook, Instagram, YouTube, TikTok — never LinkedIn), e.g.
    # «حمّل معين من هنا: https://getmaeen.com/ واكتب «تجربة» في تعليق وأبعت لك كود الخطة المجانية: 30 دقيقة كل شهر.»
    # It is the post's one call to action, and works whether or not the fixed voice is switched on.
    standing_cta: str = Field(default="", max_length=400)  # end of every caption on the four «تجربة» platforms
    standing_cta_short: str = Field(default="", max_length=40)  # on the design / last video scene: «اكتب تجربة بالتعليقات»
    standing_cta_since: str = ""  # set by the server when the line is first saved
    cta_backfill: bool = False  # the page comments the line on every Facebook/Instagram post, new and old
    standing_cta_in_caption: bool = True  # ...and/or it ends the caption of every new post


def get(project) -> VoiceCharter | None:
    """The project's charter when it is switched on and has at least one conviction, else None."""
    brand = getattr(project, "brand_profile", None)
    data = (getattr(brand, "voice_charter", None) or {}) if brand else {}
    try:
        charter = VoiceCharter.model_validate(data)
    except ValueError:
        return None
    charter.convictions = [c for c in charter.convictions if c.title.strip()]  # a blank row from the form
    return charter if charter.enabled and charter.convictions else None


STANDING_CTA_PLATFORMS = ("facebook", "instagram", "youtube", "tiktok")  # «تجربة» platforms; never LinkedIn


def standing(project) -> VoiceCharter | None:
    """The brand's saved charter when it has a standing call to action (on or off the fixed voice), else None."""
    brand = getattr(project, "brand_profile", None)
    try:
        charter = VoiceCharter.model_validate((getattr(brand, "voice_charter", None) or {}) if brand else {})
    except ValueError:
        return None
    return charter if charter.standing_cta.strip() else None


def with_standing_cta(caption: str, charter: VoiceCharter | None, platform: str, limit: int = 2200) -> str:
    """The caption ending with the standing call to action, once (not added again, nor past the platform limit)."""
    line = (charter.standing_cta.strip() if charter and charter.standing_cta_in_caption else "")
    if not line or platform not in STANDING_CTA_PLATFORMS:
        return caption
    links = re.findall(r"https?://\S+", line)
    if line in caption or any(u.rstrip(".،,)»/") in caption for u in links):
        return caption
    out = f"{caption.rstrip()}\n\n{line}"
    return out if len(out) <= limit else caption


def standing_prompt(charter: VoiceCharter) -> str:
    """Told to the model so the post keeps exactly one call to action: the fixed line, added by the code."""
    return ("<standing_cta>\nEvery Facebook/Instagram/YouTube/TikTok caption ends with this fixed line, added automatically after "
            f"your caption: «{charter.standing_cta.strip()}». It is the post's only call to action: do not write "
            "another call to action, link or 'comment' request in the caption, and do not repeat this line."
            + (f" The cta field is exactly: «{charter.standing_cta_short.strip()}»." if charter.standing_cta_short.strip()
               else "") + "\n</standing_cta>")


def context_block(charter: VoiceCharter) -> str:
    convictions = "\n".join(f"{i}. {c.title}" + (f"\n   lived moments: {c.story}" if c.story else "")
                            for i, c in enumerate(charter.convictions, 1))
    return ("<owner_voice>\n"
            f"rule: {charter.rule}\n"
            + (f"speaker: {charter.persona}\n" if charter.persona else "")
            + f"convictions:\n{convictions}\n"
            + f"no_price: {'yes' if charter.no_price else 'no'}\n</owner_voice>")


def assign_convictions(charter: VoiceCharter, n: int, start: int = 0) -> list[int]:
    """One conviction per post (1-based), in turn, so a campaign keeps coming back to all of them."""
    k = len(charter.convictions)
    return [(start + i) % k + 1 for i in range(n)]


def next_conviction(session, project_id) -> int:
    """Where the rotation continues: one after the conviction of the newest post that has one."""
    from sqlalchemy import select

    from app.models import ContentItem

    rows = session.scalars(select(ContentItem.design).where(ContentItem.project_id == project_id)
                           .order_by(ContentItem.created_at.desc()).limit(30)).all()
    for design in rows:
        c = (design or {}).get("conviction")
        if isinstance(c, int) and c > 0:
            return c  # 1-based last -> 0-based next
    return 0


def issues(items, charter: VoiceCharter) -> list[str]:
    """What a generated campaign does against the charter, so the model rewrites those parts."""
    out: list[str] = []
    openings = {}
    for i, it in enumerate(items, 1):
        if charter.no_price:
            scenes = " ".join(getattr(it.design, "video_scenes", []) or [])
            text = f"{it.headline} {it.caption} {it.cta} {scenes}"
            m = PRICE_PATTERN.search(text)
            if m:
                out.append(f"item {i}: mentions price or a sales push (\"{m.group(0).strip()}\"); the owner's voice "
                           "never repeats the price: remove it and keep one light step")
        first = " ".join((it.caption or "").split()[:2])
        if first:
            openings.setdefault(first, []).append(i)
    for first, nums in openings.items():
        if len(nums) > 1:
            out.append(f"items {nums} open with the same words \"{first}\": the voice stays, the first sentence "
                       "must change (situation, question, number or confession)")
    return out


def blocks_angle(charter: VoiceCharter | None, angle: str) -> bool:
    """A price-led angle does not fit a no-price voice."""
    return bool(charter and charter.no_price and angle == "عرض محدود")
