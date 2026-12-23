"""Results of published posts: fetched from Meta (Facebook / Instagram) or typed in by hand."""
import logging
import uuid
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.insights import lessons
from app.models import ContentItem, PostMetric, PostMetricSnapshot, Publication, SocialComment, SocialConnection

log = logging.getLogger(__name__)
FIELDS = ("views", "reach", "likes", "comments", "shares", "saves", "clicks", "avg_watch_s", "completion")
FETCH_DAYS = 45  # Meta keeps changing numbers for a few weeks; older posts are left as they are
CHECKPOINTS = {"h24": timedelta(hours=24), "d7": timedelta(days=7)}
CHECKPOINT_GRACE = timedelta(hours=48)  # first fetch inside this window after the checkpoint freezes it;
# later than that the checkpoint is honestly missing, never backfilled with today's numbers
MIN_RATE_DENOMINATOR = 30  # below this reach/views a rate is noise (1 like / 4 views = "25%"): report counts only


def engagement_rate(engagement: int, denominator: int | None) -> float | None:
    """Weighted rate, or None when it would mislead: tiny/zero denominator, or more engagement than
    the denominator itself (reach undercounted to 0 while views exist) — the old 300%/600% rows."""
    if not denominator or denominator < MIN_RATE_DENOMINATOR or engagement > denominator:
        return None
    return round(engagement / denominator, 4)


def _engagement(d: dict) -> int:
    return sum(d.get(k) or 0 for k in ("likes", "comments", "shares", "saves"))


def capture_snapshots(session: Session, pub: Publication, row: PostMetric, now: datetime | None = None) -> int:
    """Freeze this post's numbers at any checkpoint (24h / 7d) whose window the fetch landed in."""
    if not pub.published_at:
        return 0
    now = now or utcnow()
    published = pub.published_at if pub.published_at.tzinfo else pub.published_at.replace(tzinfo=now.tzinfo)
    made = 0
    for name, delta in CHECKPOINTS.items():
        due = published + delta
        if not (due <= now <= due + CHECKPOINT_GRACE):
            continue
        exists = session.scalar(select(PostMetricSnapshot).where(
            PostMetricSnapshot.publication_id == pub.id, PostMetricSnapshot.checkpoint == name))
        if exists is not None:
            continue
        session.add(PostMetricSnapshot(publication_id=pub.id, project_id=pub.project_id, checkpoint=name,
                                       captured_at=now, **{k: getattr(row, k) for k in FIELDS}))
        made += 1
    return made


class MetricsError(RuntimeError):
    pass


def _row(session: Session, pub: Publication) -> PostMetric:
    row = session.scalar(select(PostMetric).where(PostMetric.publication_id == pub.id))
    if row is None:
        row = PostMetric(publication_id=pub.id, project_id=pub.project_id)
        session.add(row)
    return row


def as_dict(m: PostMetric | None) -> dict | None:
    if m is None:
        return None
    d = {k: getattr(m, k) for k in FIELDS}
    return d | {"source": m.source, "note": m.note, "fetched_at": m.fetched_at.isoformat() if m.fetched_at else None,
                "score": lessons.score(d)}


def save_manual(session: Session, pub: Publication, values: dict) -> PostMetric:
    if pub.status != "published":
        raise MetricsError("سجّل النتائج بعد نشر المنشور")
    row = _row(session, pub)
    for k in FIELDS:
        if k in values:
            v = values[k]
            setattr(row, k, None if v is None or v == "" else (float(v) if k in ("avg_watch_s", "completion") else int(v)))
    row.source, row.note, row.fetched_at = "manual", "", utcnow()
    capture_snapshots(session, pub, row)
    session.commit()
    return row


def fetch_meta(session: Session, pub: Publication, client=None) -> PostMetric | None:
    """Pull the numbers of one Facebook / Instagram publication. None when it isn't a Meta post we can read."""
    from app.designs.canva.crypto import decrypt
    from app.social.meta import MetaClient, MetaError

    if pub.status != "published" or not pub.external_id or pub.platform not in ("facebook", "instagram"):
        return None
    conn = session.scalar(select(SocialConnection).where(
        SocialConnection.project_id == pub.project_id, SocialConnection.platform == pub.platform))
    if conn is None or conn.status == "expired":
        return None
    client = client or MetaClient()
    token = decrypt(conn.token_enc)
    item = session.get(ContentItem, pub.content_item_id)
    video = bool(item and item.media_type == "video")
    try:
        if pub.platform == "instagram":
            raw = client.ig_media_stats(pub.external_id, token)
        elif video:
            raw = client.fb_video_stats(pub.external_id, token, conn.account_id)
        else:
            raw = client.fb_post_stats(pub.external_id, token)
    except (MetaError, httpx.HTTPError) as exc:
        log.warning("metrics for %s failed: %s", pub.id, exc)
        row = _row(session, pub)
        if row.source != "manual":  # never overwrite numbers the user typed in
            row.source, row.note, row.fetched_at = "meta", f"تعذّر جلب النتائج: {exc}"[:300], utcnow()
        session.commit()
        return row
    row = _row(session, pub)
    for k in ("views", "reach", "likes", "comments", "shares", "saves", "clicks"):
        if isinstance(raw.get(k), (int, float)):
            setattr(row, k, int(raw[k]))
    if isinstance(raw.get("avg_watch_ms"), (int, float)):
        row.avg_watch_s = round(raw["avg_watch_ms"] / 1000, 2)
    if raw.get("complete_views") and row.views:
        row.completion = round(min(1.0, raw["complete_views"] / row.views), 3)
    missing = [k for k in ("reach", "views") if getattr(row, k) is None]
    row.source, row.fetched_at = "meta", utcnow()
    if len(missing) < 2:
        row.note = ""
    elif raw.get("error"):  # say what Meta answered, so a missing permission is told from a retired metric
        row.note = f"الوصول غير متاح، ردّ Meta: {raw['error']}"[:300]
    else:
        row.note = "بعض الأرقام غير متاحة: أعد ربط الحساب مع صلاحيات النتائج (instagram_manage_insights, read_insights)"
    capture_snapshots(session, pub, row)
    session.commit()
    return row


def refresh(session: Session, project_id: uuid.UUID | None = None, client=None) -> dict:
    """Fetch the latest numbers of recent Meta publications (one project, or all)."""
    since = utcnow() - timedelta(days=FETCH_DAYS)
    q = select(Publication).where(Publication.status == "published", Publication.published_at >= since,
                                  Publication.platform.in_(("facebook", "instagram")))
    if project_id:
        q = q.where(Publication.project_id == project_id)
    done = failed = 0
    for pub in session.scalars(q).all():
        try:
            row = fetch_meta(session, pub, client)
        except Exception:  # noqa: BLE001 - one bad post must not stop the rest
            log.exception("metrics refresh failed for %s", pub.id)
            session.rollback()
            failed += 1
            continue
        if row is not None:
            done += 1
            failed += 1 if row.note.startswith("تعذّر") else 0
    return {"updated": done, "failed": failed, "followers": refresh_followers(session, project_id, client)}


def refresh_followers(session: Session, project_id: uuid.UUID | None = None, client=None) -> int:
    """Followers of each connected Facebook Page / Instagram account (to judge reach against the audience)."""
    from app.designs.canva.crypto import decrypt
    from app.social.meta import MetaClient

    q = select(SocialConnection).where(SocialConnection.platform.in_(("facebook", "instagram")),
                                       SocialConnection.status != "expired")
    if project_id:
        q = q.where(SocialConnection.project_id == project_id)
    done = 0
    for conn in session.scalars(q).all():
        try:
            n = (client or MetaClient()).followers(conn.platform, conn.account_id, decrypt(conn.token_enc))
        except Exception as exc:  # noqa: BLE001 - one account must not stop the others (or the results)
            log.warning("followers of %s failed: %s", conn.id, exc)
            continue
        if n is not None:
            conn.followers, conn.followers_at = n, utcnow()
            done += 1
    session.commit()
    return done


def project_results(session: Session, project_id: uuid.UUID, campaign_id: uuid.UUID | None = None,
                    platform: str | None = None, start: date | None = None, end: date | None = None) -> list[dict]:
    pubs = session.scalars(select(Publication).where(Publication.project_id == project_id,
                                                     Publication.status == "published")
                           .order_by(Publication.published_at.desc())).all()
    metrics = {m.publication_id: m for m in session.scalars(
        select(PostMetric).where(PostMetric.project_id == project_id)).all()}
    snapshots: dict = {}
    for snap in session.scalars(select(PostMetricSnapshot).where(PostMetricSnapshot.project_id == project_id)):
        snapshots.setdefault(snap.publication_id, {})[snap.checkpoint] = {
            **{k: getattr(snap, k) for k in FIELDS},
            "captured_at": snap.captured_at.isoformat() if snap.captured_at else None,
            "engagement_rate": engagement_rate(_engagement({k: getattr(snap, k) for k in FIELDS}),
                                               snap.reach or snap.views)}
    ids = {p.content_item_id for p in pubs}
    items = {i.id: i for i in session.scalars(select(ContentItem).where(ContentItem.id.in_(ids)))} if ids else {}
    out = []
    for p in pubs:
        item = items.get(p.content_item_id)  # one query for all posts, not one per publication
        if platform and p.platform != platform:
            continue
        if campaign_id and (item is None or item.campaign_id != campaign_id):
            continue
        published_day = p.published_at.date() if p.published_at else None
        if start and (published_day is None or published_day < start):
            continue
        if end and (published_day is None or published_day > end):
            continue
        out.append({"publication_id": str(p.id), "platform": p.platform, "url": p.external_url,
                    "published_at": p.published_at.isoformat() if p.published_at else None,
                    "headline": item.headline if item else "", "media_type": item.media_type if item else "image",
                    "campaign_id": str(item.campaign_id) if item else None, "metrics": as_dict(metrics.get(p.id)),
                    "snapshots": snapshots.get(p.id, {}),
                    "format": {k: (item.design or {}).get(k) for k in ("story_format", "hook_style", "cta_style")}
                    if item else {}})
    return out


def funnel(session: Session, project_id: uuid.UUID) -> dict:
    """Trial funnel from what this system actually records: keyword comments, codes issued, claim
    links sent/opened. Downloads and activations happen outside it (site / license server), so they
    are reported as unknown (None), never as zero."""
    comments = session.scalars(select(SocialComment).where(SocialComment.project_id == project_id)).all()
    requests = [c for c in comments if (c.handled_by or "").startswith("rule:")]
    by_platform: dict[str, dict] = {}
    for c in requests:
        row = by_platform.setdefault(c.platform, {"platform": c.platform, "requests": 0, "codes_issued": 0,
                                                  "claim_links_sent": 0, "claim_links_opened": 0})
        row["requests"] += 1
        row["codes_issued"] += 1 if c.trial_code else 0
        row["claim_links_sent"] += 1 if c.claim_token_hash else 0
        row["claim_links_opened"] += 1 if c.claimed_at else 0
    return {"trial_requests": len(requests),
            "codes_issued": sum(1 for c in requests if c.trial_code),
            "claim_links_sent": sum(1 for c in requests if c.claim_token_hash),
            "claim_links_opened": sum(1 for c in requests if c.claimed_at),
            "downloads": None, "activations": None,
            "unknown_note": "التحميل والتفعيل لا مصدر لهما داخل النظام بعد؛ غير معروف لا صفر",
            "by_platform": sorted(by_platform.values(), key=lambda r: r["platform"])}


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def format_medians(rows: list[dict]) -> dict:
    """Median 7-day results per format dimension (story format / hook / CTA / platform): the number
    a format is judged by, not its single best post. Only real d7 snapshots count."""
    out = {}
    for dim in ("story_format", "hook_style", "cta_style", "platform"):
        groups: dict[str, list[dict]] = {}
        for r in rows:
            snap = (r.get("snapshots") or {}).get("d7")
            key = r["platform"] if dim == "platform" else (r.get("format") or {}).get(dim)
            if snap and key:
                groups.setdefault(key, []).append(snap)
        out[dim] = [{"key": key, "n": len(snaps),
                     "median_views": _median([x["views"] for x in snaps if x.get("views") is not None]),
                     "median_reach": _median([x["reach"] for x in snaps if x.get("reach") is not None]),
                     "median_engagement": _median([_engagement(x) for x in snaps]),
                     "engagement_rate": engagement_rate(sum(_engagement(x) for x in snaps),
                                                        sum(x.get("reach") or x.get("views") or 0 for x in snaps))}
                    for key, snaps in sorted(groups.items())]
    return out


def project_summary(session: Session, project_id: uuid.UUID, campaign_id: uuid.UUID | None = None,
                    platform: str | None = None, start: date | None = None, end: date | None = None) -> dict:
    """Aggregate comparable KPIs without treating missing metrics as zero performance."""
    rows = project_results(session, project_id, campaign_id, platform, start, end)
    measured = [r for r in rows if r["metrics"] and any(r["metrics"].get(k) is not None for k in FIELDS)]
    totals = {k: sum((r["metrics"].get(k) or 0) for r in measured) for k in
              ("views", "reach", "likes", "comments", "shares", "saves", "clicks")}
    engagement = totals["likes"] + totals["comments"] + totals["shares"] + totals["saves"]
    denominator = totals["reach"] or totals["views"]

    def group(key: str) -> list[dict]:
        out = []
        for value in sorted({r[key] for r in rows}):
            subset = [r for r in measured if r[key] == value]
            m = {k: sum((r["metrics"].get(k) or 0) for r in subset) for k in ("views", "reach", "likes", "comments", "shares", "saves", "clicks")}
            e = m["likes"] + m["comments"] + m["shares"] + m["saves"]
            d = m["reach"] or m["views"]
            out.append({"key": value, "posts": len([r for r in rows if r[key] == value]),
                        "measured": len(subset), **m, "engagement_rate": engagement_rate(e, d)})
        return out

    top = sorted(measured, key=lambda r: (r["metrics"].get("score") or 0), reverse=True)[:5]
    recommendations = []
    if rows and not measured:
        recommendations.append({"priority": "high", "type": "measurement", "title": "فعّل قياس النتائج",
                                "reason": "لا توجد أرقام أداء قابلة للمقارنة ضمن الفلتر الحالي.",
                                "action": "اربط صلاحيات Insights أو سجّل نتائج المنشورات يدويًا بعد النشر."})
    elif rows and len(measured) / len(rows) < 0.5:
        recommendations.append({"priority": "medium", "type": "measurement", "title": "ارفع تغطية القياس",
                                "reason": f"تم قياس {len(measured)} من أصل {len(rows)} منشورًا فقط.",
                                "action": "أكمل بيانات الوصول والتفاعل قبل مقارنة الحملات."})
    if measured and denominator and engagement / denominator < 0.02:
        recommendations.append({"priority": "high", "type": "content", "title": "اختبر افتتاحية وCTA أقوى",
                                "reason": f"معدل التفاعل الحالي {engagement / denominator:.1%}.",
                                "action": "أعد إنتاج أفضل فكرة بعنوان أقصر، سؤال مباشر، ودعوة واضحة للفعل.",
                                "execution": {"objective": "engagement", "duration_days": 7, "post_count": 5,
                                              "platforms": [platform or (top[0]["platform"] if top else "instagram")],
                                              "tone": "عملية", "brief": "حسّن افتتاحية المنشورات وCTA اعتمادًا على أفضل المنشورات السابقة، مع رسائل قصيرة قابلة للقياس."}})
    for platform_row in sorted([x for x in group("platform") if x["engagement_rate"] is not None],
                               key=lambda x: x["engagement_rate"], reverse=True):
        if len(group("platform")) > 1:
            recommendations.append({"priority": "medium", "type": "platform", "title": f"ضاعف الاختبار على {platform_row['key']}",
                                    "reason": f"حققت أعلى معدل تفاعل قابل للقياس: {platform_row['engagement_rate']:.1%}.",
                                    "action": "انقل أفضل قالب ورسالة إلى نسختين إضافيتين على هذه المنصة.",
                                    "execution": {"objective": "engagement", "duration_days": 7, "post_count": 5,
                                                  "platforms": [platform_row["key"]], "tone": "عملية",
                                                  "brief": f"حملة اختبارية على {platform_row['key']} تعيد استخدام أفضل فكرة وقالب من المنشورات السابقة."}})
            break
    return {"published": len(rows), "measured": len(measured), "coverage": round(len(measured) / len(rows), 4) if rows else 0,
            **totals, "engagement": engagement, "engagement_rate": engagement_rate(engagement, denominator),
            "by_platform": group("platform"), "by_campaign": group("campaign_id"),
            "funnel": funnel(session, project_id), "medians": format_medians(rows),
            "top_posts": [{"publication_id": r["publication_id"], "headline": r["headline"], "platform": r["platform"],
                           "score": r["metrics"].get("score"),
                           "engagement_rate": engagement_rate(_engagement(r["metrics"]),
                                                              r["metrics"].get("reach") or r["metrics"].get("views"))} for r in top],
            "recommendations": recommendations}


def performance_alerts(session: Session, project_id: uuid.UUID, today: date | None = None) -> list[dict]:
    """Detect measurable drops and measurement stalls using two comparable 7-day windows."""
    today = today or utcnow().date()
    rows = project_results(session, project_id)
    recent_start, previous_start = today - timedelta(days=6), today - timedelta(days=13)

    def window_rate(subset: list[dict]) -> float | None:
        # weighted by denominator: a 4-view post with 1 like must not count as much as a 284-view post
        eng = sum(_engagement(r.get("metrics") or {}) for r in subset)
        den = sum(((r.get("metrics") or {}).get("reach") or (r.get("metrics") or {}).get("views") or 0) for r in subset)
        return engagement_rate(eng, den)

    recent = [r for r in rows if r["published_at"] and recent_start <= datetime.fromisoformat(r["published_at"]).date() <= today]
    previous = [r for r in rows if r["published_at"] and previous_start <= datetime.fromisoformat(r["published_at"]).date() < recent_start]
    alerts = []
    current, baseline = window_rate(recent), window_rate(previous)
    if current is not None and baseline is not None:
        if baseline > 0 and current < baseline * 0.6:
            alerts.append({"severity": "high", "type": "engagement_drop", "title": "هبوط مفاجئ في معدل التفاعل",
                           "reason": f"انخفض من {baseline:.1%} إلى {current:.1%} مقارنة بالـ7 أيام السابقة.",
                           "action": "راجع آخر القوالب والافتتاحيات وأوقف التوسع في النسخة الضعيفة مؤقتًا."})
    if recent and window_rate(recent) is None and not any(
            (r.get("metrics") or {}).get("reach") or (r.get("metrics") or {}).get("views") for r in recent):
        alerts.append({"severity": "medium", "type": "measurement_stall", "title": "توقف قياس المنشورات الحديثة",
                       "reason": f"هناك {len(recent)} منشورًا حديثًا بلا وصول أو تفاعل قابل للمقارنة.",
                       "action": "حدّث صلاحيات Insights أو أدخل النتائج يدويًا قبل اتخاذ قرار أداء."})
    return alerts


def project_lessons(session: Session, llm, project_id: uuid.UUID) -> dict:
    rows = []
    for r in project_results(session, project_id):
        m = r["metrics"]
        if not m or not any(m.get(k) for k in ("views", "reach", "likes")):
            continue
        pub = session.get(Publication, uuid.UUID(r["publication_id"]))
        it = session.get(ContentItem, pub.content_item_id)
        rows.append({"platform": r["platform"], "type": r["media_type"], "headline": r["headline"],
                     "caption": (it.caption if it else "")[:300], "cta": it.cta if it else "",
                     "published": r["published_at"], **{k: m[k] for k in (*FIELDS, "score") if m.get(k) is not None}})
    data = lessons.analyse(llm, rows)
    return lessons.out(lessons.save(session, project_id, data, len(rows)))
