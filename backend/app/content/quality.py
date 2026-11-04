"""Content quality checks: what a careful reviewer would catch, measured before the post reaches anyone.

Two kinds of issue, both stored on the item as `design["qa"]` and shown on its card:
- visual (measured by the Chromium renderer on every platform size): text overflowing or shrunk too far,
  text under a story's top/bottom bars, a headline too small to read;
- copy (checked on the text): caption too long for the platform, missing call to action, a forbidden brand word
  added by an edit, the same headline twice in a campaign, too many hashtags, mostly non-Arabic text for an
  Arabic brand.

Severity "error" means the post should not go out as it is; "warning" is worth a look. Nothing here blocks the
flow by itself: the reviewer decides, with the issue in front of them.
"""
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

MESSAGES = {
    "text_overflow": "النص أطول من المساحة: جزء منه سيُقص. اختصر العنوان أو الوصف",
    "text_overlap": "النص يتداخل مع زر الدعوة أو الرابط أسفل التصميم",
    "text_outside": "جزء من النص خارج حدود التصميم",
    "text_shrunk": "صُغّر الخط كثيرًا ليتسع النص ({value}%): يُفضّل نص أقصر",
    "unsafe_zone": "في مقاس الستوري: نص تحت شريط المنصة أعلى أو أسفل الشاشة",
    "headline_small": "العنوان صغير يصعب قراءته على الجوال",
    "caption_long": "النص أطول من حد المنصة ({value} حرف)",
    "caption_short": "النص قصير جدًا ({value} حرف)",
    "no_cta": "لا توجد دعوة لاتخاذ إجراء (CTA)",
    "forbidden_word": "يحتوي كلمة ممنوعة في قواعد العلامة: «{value}»",
    "duplicate_headline": "العنوان نفسه مكرر في منشور آخر من الحملة",
    "too_many_hashtags": "وسوم كثيرة ({value}) لهذه المنصة",
    "not_arabic": "أغلب النص ليس بالعربية ولغة العلامة عربية",
    "headline_long": "العنوان طويل ({value} كلمة): العناوين القصيرة تُقرأ أسرع",
    "video_unreadable": "ملف الفيديو مش بيتقري: أعد التصميم",
    "video_too_short": "الفيديو قصير جدًا ({value} ث): المنصات بترفض أقل من 3 ثواني",
    "video_too_long": "الفيديو أطول من حد المنصات ({value} ث)",
    "video_long": "الفيديو طويل ({value} ث): الريلز الأقصر من 90 ثانية بتنتشر أكتر",
    "video_low_res": "دقة الفيديو قليلة ({value}): أقل من 720",
    "video_not_vertical": "الفيديو مش طولي 9:16 ({value}): هيظهر بحواف في الريلز",
    "video_wrong_shape": "مقاس الفيديو ({value}) غير المقاس المطلوب للمنصة",
    "video_choppy": "الفيديو متقطع ({value} إطار/ث)",
    "video_no_audio": "الفيديو من غير صوت خالص (لا موسيقى ولا كلام)",
    "video_silent": "صوت الفيديو واطي جدًا لدرجة إنه مش مسموع",
    "video_big": "ملف الفيديو كبير ({value} ميجا): ممكن الرفع يفشل",
    "video_voice_missing": "{value} مشهد من غير صوتك: سجّلهم من «صوتي» أو أعد التصميم",
    "unknown_price": "سعر أو نسبة غير موجودة في بيانات المنتجات أو العلامة: «{value}»",
    "unknown_number": "رقم غير موجود في بيانات المنتجات أو العلامة أو موجز الحملة: «{value}» (تأكد إنه صحيح)",
}
PLATFORM_AR = {"instagram": "إنستغرام", "instagram_feed": "إنستغرام 4:5", "instagram_story": "ستوري",
               "facebook": "فيسبوك", "tiktok": "تيك توك", "linkedin": "لينكدإن", "x": "X", "video": "الفيديو"}
HASHTAG_LIMIT = {"instagram": 10, "linkedin": 4, "facebook": 4, "x": 3, "tiktok": 6}
_AR = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")


def message(issue: dict) -> str:
    text = MESSAGES.get(issue["code"], issue["code"])
    text = text.replace("{value}", str(issue.get("value", "")))
    if issue.get("platforms"):
        text += " — " + "، ".join(PLATFORM_AR.get(p, p) for p in issue["platforms"])
    return text


def visual_issues(per_platform: dict[str, dict | None]) -> list[dict]:
    """Merge the renderer's per-size reports: one issue per code, listing the sizes it appears on."""
    merged: dict[str, dict] = {}
    for platform, qa in per_platform.items():
        for issue in (qa or {}).get("issues", []):
            m = merged.setdefault(issue["code"], {**issue, "kind": "visual", "platforms": []})
            if platform not in m["platforms"]:
                m["platforms"].append(platform)
            if issue["severity"] == "error":
                m["severity"] = "error"
            if "value" in issue and m.get("value") is not None:
                m["value"] = min(m["value"], issue["value"])
    for m in merged.values():
        if m["platforms"] == ["base"]:
            m["platforms"] = []
        else:
            m["platforms"] = [p for p in m["platforms"] if p != "base"]
    return list(merged.values())


def copy_issues(headline: str, caption: str, cta: str, platform: str, forbidden: list[str],
                language: str = "ar", sibling_headlines: list[str] | None = None) -> list[dict]:
    from app.ai.orchestrator import find_forbidden, normalize_ar

    out: list[dict] = []
    add = lambda code, severity, value=None: out.append(  # noqa: E731
        {"code": code, "severity": severity, "kind": "copy", **({"value": value} if value is not None else {})})
    caption = caption or ""
    n = len(caption)
    from app.ai.schemas import CAPTION_LIMITS  # the same limits the generator is held to

    limit = CAPTION_LIMITS.get(platform)
    if limit and n > limit:
        add("caption_long", "error", n)
    elif 0 < n < 40:
        add("caption_short", "warning", n)
    if not (cta or "").strip():
        add("no_cta", "warning")
    words = len((headline or "").split())
    if words > 12:
        add("headline_long", "warning", words)
    if word := find_forbidden(f"{headline} {caption} {cta}", forbidden):
        add("forbidden_word", "error", word)
    tags = len(re.findall(r"#\w+", caption))
    if tags > HASHTAG_LIMIT.get(platform, 10):
        add("too_many_hashtags", "warning", tags)
    if language == "ar":
        letters = _AR.findall(caption) + _LATIN.findall(caption)
        if len(letters) >= 40 and len(_AR.findall(caption)) / len(letters) < 0.5:
            add("not_arabic", "warning")
    me = normalize_ar(headline or "").strip()
    if me and any(normalize_ar(h or "").strip() == me for h in (sibling_headlines or [])):
        add("duplicate_headline", "warning")
    return out


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_PRICEY = re.compile(r"(ريال|ر\.س|﷼|%|٪|درهم|دينار|دولار|\$|خصم|SAR)", re.IGNORECASE)


def _numbers(text: str) -> list[tuple[str, bool]]:
    """(number, looks like a price / percentage) for every number in `text` (Arabic digits included)."""
    t = (text or "").translate(_DIGITS)
    out = []
    for m in _NUM.finditer(t):
        around = t[max(0, m.start() - 12):m.end() + 12]
        out.append((m.group().replace(",", ""), bool(_PRICEY.search(around))))
    return out


def fact_issues(texts: list[str], facts: str) -> list[dict]:
    """Numbers the post states that no source backs: a price, discount or statistic the AI made up is the most
    damaging mistake a post can carry. Small counts (3 خطوات) pass; prices and percentages never do unchecked."""
    known = {n for n, _ in _numbers(facts)}
    out, seen = [], set()
    for text in texts:
        for n, pricey in _numbers(text):
            if n in known or n in seen:
                continue
            try:
                small = float(n) <= 10
            except ValueError:
                small = False
            if small and not pricey:
                continue
            seen.add(n)
            out.append({"code": "unknown_price" if pricey else "unknown_number",
                        "severity": "error" if pricey else "warning", "kind": "copy", "value": n})
    return out


def summarize(issues: list[dict]) -> dict:
    for i in issues:
        i["message"] = message(i)
    errors = sum(i["severity"] == "error" for i in issues)
    return {"ok": errors == 0, "errors": errors, "warnings": len(issues) - errors, "issues": issues,
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def check_item(session: Session, item, per_platform: dict[str, dict | None] | None = None) -> dict:
    """Full report for a content item. `per_platform`: the renderer's measurements from this render; when None,
    the visual part of the item's previous report is kept (a text-only re-check)."""
    from app.models import BrandProfile, BrandRule, ContentItem

    forbidden = [r.text.lower() for r in session.scalars(select(BrandRule).where(
        BrandRule.project_id == item.project_id, BrandRule.kind == "forbidden_word"))]
    brand = session.scalar(select(BrandProfile).where(BrandProfile.project_id == item.project_id))
    siblings = [h for (h,) in session.execute(select(ContentItem.headline).where(
        ContentItem.campaign_id == item.campaign_id, ContentItem.id != item.id))]
    old = (item.design or {}).get("qa") or {}
    if per_platform is not None:
        visual = visual_issues(per_platform)
        # measured only when the HTML renderer ran; the fallback (Pillow) draws without measuring
        visual_checked = any(v for k, v in per_platform.items() if k != "video")  # the video file is not a layout
    else:
        visual = [i for i in old.get("issues", []) if i.get("kind") == "visual"]
        visual_checked = bool(old.get("visual_checked"))
    text = copy_issues(item.headline, item.caption, item.cta, item.platform, forbidden,
                       (brand.language if brand else "ar") or "ar", siblings)
    text += fact_issues(_stated_texts(item), _facts(session, item, brand))
    return {**summarize(visual + text), "visual_checked": visual_checked}


def _stated_texts(item) -> list[str]:
    d = item.design or {}
    fields = d.get("fields") or {}
    return [item.headline or "", item.caption or "", item.cta or "",
            *[str(fields.get(k) or "") for k in ("description", "price", "label", "eyebrow", "before", "after",
                                                 "step_1", "step_2", "step_3", "footer")],
            *[str(x or "") for x in (d.get("video_scenes") or []) + (d.get("video_stats") or [])
              + (d.get("video_compare") or [])]]


def _facts(session: Session, item, brand) -> str:
    """Everything the brand told us: products, brand profile, the campaign brief."""
    from app.models import Campaign, Product

    parts = [f"{p.name} {p.price} {p.description} {' '.join(p.features or [])}" for p in session.scalars(
        select(Product).where(Product.project_id == item.project_id))]
    if brand:
        parts += [brand.name or "", brand.description or "", brand.mission or "", getattr(brand, "offer", "") or "",
                  getattr(brand, "website", "") or ""]
    camp = session.get(Campaign, item.campaign_id) if item.campaign_id else None
    if camp:
        parts += [camp.brief or "", camp.strategy or ""]
    return " ".join(parts)


def blocking(item) -> list[str]:
    """Messages of the problems that should stop an approval (errors of the latest check)."""
    qa = (item.design or {}).get("qa") or {}
    return [i.get("message") or i.get("code", "") for i in qa.get("issues", []) if i.get("severity") == "error"]


def campaign_report(session: Session, campaign_id: uuid.UUID) -> dict:
    """Campaign-level variety: the same template or the same headline over and over reads as spam."""
    from app.models import ContentItem

    items = list(session.scalars(select(ContentItem).where(ContentItem.campaign_id == campaign_id)))
    templates: dict[str, int] = {}
    for it in items:
        key = ((it.design or {}).get("template_key")) or "?"
        templates[key] = templates.get(key, 0) + 1
    top = max(templates.values()) if templates else 0
    issues = []
    if len(items) >= 4 and top / len(items) > 0.6:
        issues.append({"code": "template_repetition", "severity": "warning",
                       "message": f"{top} من {len(items)} منشورات بنفس القالب: التنويع يرفع التفاعل"})
    return {"items": len(items), "templates": templates, "issues": issues,
            "items_with_errors": sum(bool(((it.design or {}).get("qa") or {}).get("errors")) for it in items)}
