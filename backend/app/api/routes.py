import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.orchestrator import AIGenerationError, AIOrchestrator
from app.ai.provider import LLMProvider, get_provider
from app.ai.schemas import CampaignRequest
from app.api import schemas as s
from app.content import service as content_service
from app.content.state_machine import ContentStatus, InvalidTransition
from app.db import get_session
from app.models import (AudienceProfile, BrandProfile, BrandRule, Campaign, ContentItem, ContentVariant,
                        CampaignJob, Product, Project, Publication)
from app.autopilot.service import is_enabled as autopilot_enabled
from app.config import settings
from app.media.library import get_library
from app.publishing.service import schedule_item_committed

router = APIRouter()


def _project(session: Session, project_id: uuid.UUID) -> Project:
    p = session.get(Project, project_id)
    if p is None or p.status == "deleted":
        raise HTTPException(404, "project not found")
    return p


@router.post("/projects", response_model=s.ProjectOut, status_code=201)
def create_project(body: s.ProjectIn, session: Session = Depends(get_session, scope="function")):
    from app.security.projects import add_creator

    p = Project(name=body.name, timezone=body.timezone)
    session.add(p)
    session.flush()
    add_creator(session, p.id)  # a reviewer / editor who creates a project works on it
    session.commit()
    return p


@router.get("/projects", response_model=list[s.ProjectOut])
def list_projects(include_archived: bool = False, session: Session = Depends(get_session, scope="function")):
    from app.security.projects import visible

    q = select(Project).order_by(Project.created_at.desc())
    if not include_archived:
        q = q.where(Project.status == "active")
    allowed = visible(session)
    if allowed is not None:  # not an admin: only the projects they work on
        q = q.where(Project.id.in_(allowed))
    return session.scalars(q).all()


@router.get("/projects/{project_id}", response_model=s.ProjectOut)
def get_project(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    return _project(session, project_id)


@router.patch("/projects/{project_id}", response_model=s.ProjectOut)
def update_project(project_id: uuid.UUID, body: s.ProjectPatch, session: Session = Depends(get_session, scope="function")):
    p = _project(session, project_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(p, k, v)
    session.commit()
    return p


@router.post("/projects/{project_id}/archive")
def archive_project(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Pause the project: hidden, autopilot stops, future scheduled posts are cancelled. Can be restored."""
    from app import projects

    return projects.archive(session, _project(session, project_id))


@router.post("/projects/{project_id}/restore")
def restore_project(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    from app import projects

    return projects.restore(session, _project(session, project_id))


@router.get("/projects/{project_id}/delete-summary")
def project_delete_summary(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    from app import projects

    p = _project(session, project_id)
    return {"name": p.name, **projects.summary(session, p.id)}


class DeleteProjectIn(BaseModel):
    confirm_name: str = ""


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: uuid.UUID, body: DeleteProjectIn | None = None, session: Session = Depends(get_session, scope="function")):
    """Permanent: the project and everything it owns (database and files). The name must be typed to confirm."""
    from app import projects

    p = _project(session, project_id)
    if body is None or body.confirm_name.strip() != p.name.strip():
        raise HTTPException(422, "اكتب اسم المشروع كما هو لتأكيد الحذف النهائي")
    try:
        projects.delete_everything(session, p)
    except projects.ProjectError as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(status_code=204)


# ---- Brand Brain ----
@router.put("/projects/{project_id}/brand", response_model=s.BrandProfileIn)
def put_brand(project_id: uuid.UUID, body: s.BrandProfileIn, session: Session = Depends(get_session, scope="function")):
    p = _project(session, project_id)
    for mid in (body.logo_media_id, body.logo_light_media_id):
        if mid and not get_library().belongs(mid, project_id):
            raise HTTPException(422, "الشعار يجب أن يكون صورة من وسائط هذا المشروع")
    for topic in body.feature_topics:
        if any(not get_library().belongs(mid, project_id) for mid in topic.media_ids):
            raise HTTPException(422, f"شاشات الميزة «{topic.title}» يجب أن تكون من وسائط هذا المشروع")
    if p.brand_profile is None:
        p.brand_profile = BrandProfile(**body.model_dump())
    else:
        # a client that does not send the voice charter (an older page, a script) keeps the saved one
        keep = {k for k in ("voice_charter", "feature_topics") if k not in body.model_fields_set}
        for k, v in body.model_dump(exclude=keep).items():
            setattr(p.brand_profile, k, v)
    _stamp_standing_cta(p.brand_profile)
    session.commit()
    return p.brand_profile


def _stamp_standing_cta(brand: BrandProfile) -> None:
    """When the standing call to action is first saved, remember when: posts published before it never had it in
    their caption (they can get it as a comment), posts after it do."""
    vc = dict(brand.voice_charter or {})
    if (vc.get("standing_cta") or "").strip() and not vc.get("standing_cta_since"):
        from app.db import utcnow
        vc["standing_cta_since"] = utcnow().isoformat()
        brand.voice_charter = vc


@router.put("/projects/{project_id}/audience", response_model=s.AudienceIn)
def put_audience(project_id: uuid.UUID, body: s.AudienceIn, session: Session = Depends(get_session, scope="function")):
    p = _project(session, project_id)
    if p.audience_profile is None:
        p.audience_profile = AudienceProfile(**body.model_dump())
    else:
        for k, v in body.model_dump().items():
            setattr(p.audience_profile, k, v)
    session.commit()
    return p.audience_profile


@router.post("/projects/{project_id}/products", response_model=s.ProductOut, status_code=201)
def add_product(project_id: uuid.UUID, body: s.ProductIn, session: Session = Depends(get_session, scope="function")):
    p = _project(session, project_id)
    prod = Product(**body.model_dump())
    p.products.append(prod)
    session.commit()
    return prod


@router.get("/projects/{project_id}/products", response_model=list[s.ProductOut])
def list_products(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    return _project(session, project_id).products


@router.get("/projects/{project_id}/brand-brain")
def brand_brain(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    p = _project(session, project_id)
    from app.video.templates.registry import options as video_template_options

    return {
        "brand": s.BrandProfileIn.model_validate(p.brand_profile, from_attributes=True) if p.brand_profile else None,
        "audience": s.AudienceIn.model_validate(p.audience_profile, from_attributes=True) if p.audience_profile else None,
        "products": [s.ProductOut.model_validate(x, from_attributes=True) for x in p.products],
        "rules": [s.RuleOut.model_validate(x, from_attributes=True) for x in p.rules],
        "video_templates": video_template_options(),
    }


@router.delete("/projects/{project_id}/products/{product_id}", status_code=204)
def delete_product(project_id: uuid.UUID, product_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    prod = session.get(Product, product_id)
    if prod is None or prod.project_id != project_id:
        raise HTTPException(404, "product not found")
    session.delete(prod)
    session.commit()
    return Response(status_code=204)


@router.delete("/projects/{project_id}/rules/{rule_id}", status_code=204)
def delete_rule(project_id: uuid.UUID, rule_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    rule = session.get(BrandRule, rule_id)
    if rule is None or rule.project_id != project_id:
        raise HTTPException(404, "rule not found")
    session.delete(rule)
    session.commit()
    return Response(status_code=204)


@router.post("/projects/{project_id}/rules", response_model=s.RuleOut, status_code=201)
def add_rule(project_id: uuid.UUID, body: s.RuleIn, session: Session = Depends(get_session, scope="function")):
    p = _project(session, project_id)
    rule = BrandRule(**body.model_dump())
    p.rules.append(rule)
    session.commit()
    return rule


# ---- Campaigns ----
def get_llm() -> LLMProvider:
    return get_provider()


@router.get("/projects/{project_id}/campaign-suggestion")
def campaign_suggestion(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Return a deterministic, unused campaign angle so the form never repeats old briefs."""
    _project(session, project_id)
    previous = list(session.scalars(select(Campaign).where(Campaign.project_id == project_id).order_by(Campaign.created_at)))
    used = " ".join(f"{c.name} {c.brief} {c.strategy}" for c in previous).casefold()
    from app.content import voice
    from app.content.angles import ANGLES

    charter = voice.get(_project(session, project_id))
    options = [(a, t, b) for a, t, b, _ in ANGLES if not voice.blocks_angle(charter, a)]
    for angle, tone, brief in options:
        if angle.casefold() not in used:
            return {"angle": angle, "tone": tone, "brief": brief, "used_campaigns": len(previous)}
    angle, tone, brief = options[len(previous) % len(options)]
    return {"angle": angle, "tone": tone, "brief": brief + " غيّر الأمثلة والافتتاحية عن الحملات السابقة.", "used_campaigns": len(previous)}


def _job_for_key(session: Session, project_id: uuid.UUID, key: str) -> CampaignJob | None:
    """Keys are unique across the table, but a key only ever answers for its own project: the same key sent
    for another project is a client error, never that project's job."""
    job = session.scalar(select(CampaignJob).where(CampaignJob.idempotency_key == key))
    if job is not None and job.project_id != project_id:
        raise HTTPException(409, "idempotency-key مستخدم لمشروع آخر")
    return job


@router.post("/projects/{project_id}/campaigns", response_model=None, status_code=201)
def create_campaign(
    project_id: uuid.UUID,
    body: CampaignRequest,
    request: Request,
    session: Session = Depends(get_session, scope="function"),
    llm: LLMProvider = Depends(get_llm),
):
    _project(session, project_id)
    if request.headers.get("x-async", "").lower() == "true":
        key = (request.headers.get("idempotency-key") or "").strip()
        if len(key) > 120:  # cutting it would make two different keys that share a prefix the same job
            raise HTTPException(400, "idempotency-key أطول من 120 حرفًا")
        key = key or str(uuid.uuid4())
        if key.startswith("autopilot:"):  # reserved for the autopilot's own jobs
            raise HTTPException(400, "idempotency-key غير مسموح")
        job = _job_for_key(session, project_id, key)
        if job is None:
            session.add(CampaignJob(project_id=project_id, idempotency_key=key, request=body.model_dump(mode="json")))
            try:
                session.commit()
            except IntegrityError:  # the same key arrived twice at once: the first request's job wins
                session.rollback()
            job = _job_for_key(session, project_id, key)
        return JSONResponse(status_code=202, content={"job_id": str(job.id), "status": job.status, "idempotency_key": job.idempotency_key})
    try:
        campaign = AIOrchestrator(session, llm).generate_campaign(project_id, body)
        return s.CampaignApi.model_validate(campaign, from_attributes=True)
    except AIGenerationError as exc:
        raise HTTPException(502, f"AI generation failed: {exc}")


@router.get("/projects/{project_id}/campaign-jobs/{job_id}")
def campaign_job_status(project_id: uuid.UUID, job_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    job = session.get(CampaignJob, job_id)
    if job is None or job.project_id != project_id:
        raise HTTPException(404, "campaign job not found")
    out = {"job_id": str(job.id), "status": job.status, "error": job.error}
    if job.campaign_id:
        campaign = session.get(Campaign, job.campaign_id)
        out["campaign_id"] = str(job.campaign_id)
        if campaign:
            out["campaign"] = s.CampaignApi.model_validate(campaign, from_attributes=True).model_dump(mode="json")
    return out


@router.get("/projects/{project_id}/campaigns/{campaign_id}", response_model=s.CampaignApi)
def get_campaign(project_id: uuid.UUID, campaign_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    c = session.get(Campaign, campaign_id)
    if c is None or c.project_id != project_id:
        raise HTTPException(404, "campaign not found")
    return c


def _item(session: Session, item_id: uuid.UUID) -> ContentItem:
    item = session.get(ContentItem, item_id)
    if item is None:
        raise HTTPException(404, "content item not found")
    return item


def _apply(session: Session, fn, item: ContentItem, *args):
    try:
        fn(session, item, *args)
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc))
    session.commit()
    return item


@router.post("/content-items/{item_id}/transition", response_model=s.ContentItemApi)
def transition_item(item_id: uuid.UUID, to: ContentStatus, session: Session = Depends(get_session, scope="function")):
    return _apply(session, lambda ss, it: content_service.move(ss, it, to), _item(session, item_id))


@router.post("/content-items/{item_id}/submit", response_model=s.ContentItemApi)
def submit_item(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    return _apply(session, content_service.submit_for_approval, _item(session, item_id))


@router.post("/content-items/{item_id}/approve", response_model=s.ContentItemApi)
def approve_item(item_id: uuid.UUID, force: bool = False, session: Session = Depends(get_session, scope="function")):
    from app.content.quality import blocking

    item = _item(session, item_id)
    problems = blocking(item)
    if problems and not force:  # a known error is not approved by one click: the reviewer confirms it on purpose
        raise HTTPException(409, "فحص الجودة وجد مشكلة: " + "؛ ".join(problems[:3]) +
                            ". عدّل المنشور أو اعتمده رغم الملاحظة.")
    note = ("approved despite quality check: " + "; ".join(problems[:3]))[:290] if problems else ""
    item = _apply(session, lambda ss, it: content_service.approve(ss, it, note), item)
    if settings.auto_schedule_on_approval or autopilot_enabled(session, item.project_id):
        schedule_item_committed(session, item)
    return item


@router.post("/content-items/{item_id}/reject", response_model=s.ContentItemApi)
def reject_item(item_id: uuid.UUID, body: s.RejectIn, session: Session = Depends(get_session, scope="function")):
    return _apply(session, content_service.reject, _item(session, item_id), body.reason)


@router.patch("/content-items/{item_id}", response_model=s.ContentItemApi)
def patch_item(item_id: uuid.UUID, body: s.ContentPatch, session: Session = Depends(get_session, scope="function")):
    item = _item(session, item_id)
    changes = body.model_dump(exclude_unset=True)
    # Origin caption / mandatory first comment may be corrected after approval and
    # scheduling (e.g. beta wording) without cancelling, unapproving or re-rendering.
    # Anything else on approved content stays locked; publishing/published is locked.
    copy_only = bool(changes) and set(changes) <= {"caption", "pinned_comment"}
    if item.status == ContentStatus.ARCHIVED.value or (
            item.status == ContentStatus.APPROVED.value and not copy_only):
        raise HTTPException(409, "approved or archived content cannot be edited")
    if copy_only and session.scalar(select(Publication.id).where(
            Publication.content_item_id == item.id,
            Publication.status.in_(("publishing", "published")))) is not None:
        raise HTTPException(409, "publishing or published content cannot be edited")
    apply_edit(item, changes)
    if {"headline", "caption", "cta"} & set(changes):  # re-check the copy at once; layout is re-measured on re-render
        from app.content.quality import check_item
        item.design = {**(item.design or {}), "qa": check_item(session, item)}
    session.commit()
    return item


def apply_edit(item: ContentItem, changes: dict) -> None:
    """Put an edit on the item (not committed): plain columns, and the design keys inside item.design."""
    changes = dict(changes)
    for k in ("look", "template_key"):  # the post's look / layout, chosen by the reviewer
        if changes.get(k):
            extra = {"look_chosen": True} if k == "look" and changes[k] != (item.design or {}).get("look") else {}
            item.design = {**(item.design or {}), k: changes.pop(k), **extra}
        changes.pop(k, None)
    if "video_template" in changes:  # per-post override of the project's video template ("" = back to the project's)
        vt = (changes.pop("video_template") or "").strip()
        design = {k: v for k, v in (item.design or {}).items() if k != "video_template"}
        item.design = {**design, "video_template": vt} if vt else design
    pinned = changes.pop("pinned_comment", None)
    if pinned is not None:
        item.design = {**(item.design or {}), "pinned_comment": pinned.strip()[:1000]}
    texts = changes.pop("fields", None)
    if texts:
        allowed = ("eyebrow", "description", "price", "label", "footer", "before", "after", "step_1", "step_2", "step_3")
        fields = {**(item.design or {}).get("fields", {})}
        fields.update({k: (v or "").strip()[:140] for k, v in texts.items() if k in allowed})
        item.design = {**(item.design or {}), "fields": fields}
    design_keys = {k: changes.pop(k) for k in ("image_media_id", "video_scenes", "video_broll", "video_media", "video_stats", "video_compare") if k in changes}
    for k, v in changes.items():
        if v is not None:
            setattr(item, k, v)
    if design_keys:  # reassign: JSON columns only persist a new dict
        fields = {**(item.design or {}).get("fields", {})}
        if "image_media_id" in design_keys:
            fields["image_media_id"] = (design_keys.pop("image_media_id") or "").strip()[:40]
        item.design = {**item.design, "fields": fields, **{
            k: ([x.strip()[:160] for x in (v or [])] if k in ("video_media", "video_stats", "video_compare")  # positional: keep empty slots
                else [x.strip()[:90] for x in (v or []) if x.strip()])
            for k, v in design_keys.items()}}


@router.get("/projects/{project_id}/campaigns/{campaign_id}/quality")
def campaign_quality(project_id: uuid.UUID, campaign_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    c = session.get(Campaign, campaign_id)
    if c is None or c.project_id != project_id:
        raise HTTPException(404, "campaign not found")
    from app.content.quality import campaign_report
    return campaign_report(session, campaign_id)


@router.get("/content-items/{item_id}/history")
def item_history(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _item(session, item_id)
    return [{"from": h.from_status, "to": h.to_status, "note": h.note, "at": h.at, "by": h.actor}
            for h in content_service.history(session, item_id)]


@router.get("/projects/{project_id}/campaigns", response_model=list[s.CampaignSummary])
def list_campaigns(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    return session.scalars(
        select(Campaign).where(Campaign.project_id == project_id).order_by(Campaign.created_at.desc())
    ).all()


@router.post("/projects/{project_id}/campaigns/{campaign_id}/approve-all")
def approve_all(project_id: uuid.UUID, campaign_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    from app.content.quality import blocking

    c = session.get(Campaign, campaign_id)
    if c is None or c.project_id != project_id:
        raise HTTPException(404, "campaign not found")
    held = [it for it in c.items if blocking(it)]  # each of these needs its own, deliberate approval
    result = content_service.approve_all(session, [it for it in c.items if it not in held])
    result["skipped"] += [{"id": it.id, "status": it.status, "reason": "quality"} for it in held]
    session.commit()  # the approvals stand on their own; scheduling below commits item by item
    if settings.auto_schedule_on_approval or autopilot_enabled(session, project_id):
        result["auto_scheduled"], result["schedule_skipped"] = 0, []
        for item_id in result["approved"]:
            item_result = schedule_item_committed(session, session.get(ContentItem, item_id))
            result["auto_scheduled"] += len(item_result["created"])
            result["schedule_skipped"].extend(item_result["skipped"])
    session.commit()
    return {"approved": len(result["approved"]), "skipped": result["skipped"],
            "auto_scheduled": result.get("auto_scheduled", 0),
            "schedule_skipped": result.get("schedule_skipped", [])}


@router.get("/projects/{project_id}/calendar", response_model=list[s.CalendarItem])
def calendar(project_id: uuid.UUID, start: date, end: date, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    rows = session.execute(
        select(ContentItem, Campaign.name).join(Campaign, Campaign.id == ContentItem.campaign_id)
        .where(ContentItem.project_id == project_id, ContentItem.planned_date >= start,
               ContentItem.planned_date <= end, ContentItem.status != ContentStatus.ARCHIVED.value)
        .order_by(ContentItem.planned_date)
    ).all()
    out = []
    for item, cname in rows:
        d = s.CalendarItem.model_validate(item)
        d.campaign_name = cname
        out.append(d)
    return out


@router.get("/projects/{project_id}/approvals", response_model=list[s.CalendarItem])
def approvals(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Everything waiting for a decision in this project, from any campaign, soonest first."""
    _project(session, project_id)
    rows = session.execute(
        select(ContentItem, Campaign.name).join(Campaign, Campaign.id == ContentItem.campaign_id)
        .where(ContentItem.project_id == project_id,
               ContentItem.status.in_([ContentStatus.PENDING_APPROVAL.value, ContentStatus.DESIGN_PENDING.value]))
        .order_by(ContentItem.planned_date.asc().nulls_last(), ContentItem.created_at)).all()
    out = []
    for item, cname in rows:
        # a post being made again from this page stays on it while it renders (it comes back for approval by itself)
        if item.status == ContentStatus.DESIGN_PENDING.value and not (item.design or {}).get("resubmit"):
            continue
        d = s.CalendarItem.model_validate(item)
        d.campaign_name = cname
        out.append(d)
    return out


# ---- Platform variants ----
PLATFORM_KEYS = ("instagram", "facebook", "tiktok", "linkedin", "x")


def _variant(session: Session, variant_id: uuid.UUID) -> ContentVariant:
    v = session.get(ContentVariant, variant_id)
    if v is None:
        raise HTTPException(404, "variant not found")
    return v


def _has_live_publication(session: Session, item_id: uuid.UUID, platform: str) -> bool:
    return session.scalar(select(Publication.id).where(
        Publication.content_item_id == item_id, Publication.platform == platform,
        Publication.status.in_(("scheduled", "publishing", "awaiting_manual", "published")))) is not None


@router.post("/content-items/{item_id}/variants", response_model=list[s.VariantApi], status_code=201)
def add_variants(item_id: uuid.UUID, body: s.VariantsIn, session: Session = Depends(get_session, scope="function"),
                 llm: LLMProvider = Depends(get_llm)):
    item = _item(session, item_id)
    bad = [p for p in body.platforms if p not in PLATFORM_KEYS]
    if bad:
        raise HTTPException(422, f"unknown platforms: {bad}")
    if body.use_ai:
        try:
            return AIOrchestrator(session, llm).adapt_content(item_id, body.platforms)
        except AIGenerationError as exc:
            raise HTTPException(502, f"AI generation failed: {exc}")
    existing = {v.platform for v in item.variants} | {item.platform}
    created = [ContentVariant(content_item_id=item.id, platform=p, caption=item.caption)
               for p in dict.fromkeys(body.platforms) if p not in existing]
    session.add_all(created)
    session.commit()
    return created


@router.patch("/variants/{variant_id}", response_model=s.VariantApi)
def patch_variant(variant_id: uuid.UUID, body: s.VariantPatch, session: Session = Depends(get_session, scope="function")):
    v = _variant(session, variant_id)
    if _has_live_publication(session, v.content_item_id, v.platform):
        raise HTTPException(409, "this version is already scheduled or published; cancel its publication first")
    v.caption = body.caption
    session.commit()
    return v


@router.delete("/variants/{variant_id}", status_code=204)
def delete_variant(variant_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    v = _variant(session, variant_id)
    if _has_live_publication(session, v.content_item_id, v.platform):
        raise HTTPException(409, "this version is already scheduled or published; cancel its publication first")
    session.delete(v)
    session.commit()
    return Response(status_code=204)
