"""Comments tab: answers that wait for approval, and "write <keyword> in the comments" rules."""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import comments as svc
from app import trial_codes
from app.ai.provider import LLMProvider
from app.api.routes import get_llm
from app.db import get_session
from app.designs.canva.crypto import encrypt
from app.models import CommentRule, ContentItem, Project, SocialComment
from app.security import actor_name

router = APIRouter()


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class RuleIn(BaseModel):
    keyword: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=1000)  # {code} = a new trial code for each person
    public_reply: str = Field("", max_length=500)
    content_item_id: uuid.UUID | None = None
    active: bool = True
    code_server: str = Field("", max_length=300)  # the app's activation server (its /admin issues codes)
    code_key: str = Field("", max_length=300)  # its admin token: stored encrypted, never sent back
    code_days: int = Field(365, ge=1, le=366)
    code_tier: Literal["trial", "free"] = "free"
    require_whatsapp: bool = False  # ask for a WhatsApp number first; code goes there, once per number


class RulePatch(BaseModel):
    keyword: str | None = Field(None, min_length=1, max_length=100)
    message: str | None = Field(None, min_length=1, max_length=1000)
    public_reply: str | None = Field(None, max_length=500)
    content_item_id: uuid.UUID | None = None
    active: bool | None = None
    code_server: str | None = Field(None, max_length=300)
    code_key: str | None = Field(None, max_length=300)  # "" keeps the saved one
    code_days: int | None = Field(None, ge=1, le=366)
    code_tier: Literal["trial", "free"] | None = None
    require_whatsapp: bool | None = None


def _project(session: Session, pid: uuid.UUID) -> Project:
    p = session.get(Project, pid)
    if p is None:
        raise HTTPException(404, "project not found")
    return p


def _comment(session: Session, cid: uuid.UUID) -> SocialComment:
    c = session.get(SocialComment, cid)
    if c is None:
        raise HTTPException(404, "comment not found")
    return c


def _rule(session: Session, rid: uuid.UUID) -> CommentRule:
    r = session.get(CommentRule, rid)
    if r is None:
        raise HTTPException(404, "rule not found")
    return r


def _rule_dict(r: CommentRule, session: Session) -> dict:
    item = session.get(ContentItem, r.content_item_id) if r.content_item_id else None
    return {"id": str(r.id), "keyword": r.keyword, "message": r.message, "public_reply": r.public_reply,
            "content_item_id": str(r.content_item_id) if r.content_item_id else None,
            "post": item.headline if item else "", "active": r.active, "sent_count": r.sent_count,
            "code_server": r.code_server, "has_code_key": bool(r.code_key_enc), "code_days": r.code_days, "code_tier": r.code_tier,
            "gives_code": trial_codes.wants_code(r.message), "require_whatsapp": r.require_whatsapp}


def _code_settings(r: CommentRule, server: str | None, key: str | None, days: int | None,
                   tier: str | None = None) -> None:
    if tier is not None:
        r.code_tier = tier
    if server is not None:
        server = server.strip().rstrip("/")
        if server:
            try:
                server = trial_codes.validate_server(server)
            except trial_codes.TrialCodeError as exc:
                raise HTTPException(422, str(exc))
        r.code_server = server
    if key:
        r.code_key_enc = encrypt(key.strip())
    if days is not None:
        r.code_days = days
    if trial_codes.wants_code(r.message) and not (r.code_server and r.code_key_enc):
        raise HTTPException(422, "الرسالة فيها {code}: أدخل عنوان خادم الأكواد ورمز الإصدار المحدود")


@router.get("/projects/{project_id}/comments")
def list_comments(project_id: uuid.UUID, show: str = "waiting", session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    return {"comments": svc.listing(session, project_id, "all" if show == "all" else "waiting"),
            "waiting": svc.waiting_count(session, project_id), **svc.state(session, project_id),
            "rules": [_rule_dict(r, session) for r in svc.rules_for(session, project_id)]}


@router.post("/projects/{project_id}/comments/refresh")
def refresh(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function"), llm: LLMProvider = Depends(get_llm)):
    """Read new comments now (instead of waiting for the worker) and draft answers for them."""
    _project(session, project_id)
    res = svc.sync(session, project_id)
    try:
        res["whatsapp"] = svc.process_whatsapp_replies(session)
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        res["whatsapp_error"] = str(exc)[:300]
    try:
        res["drafted"] = svc.draft(session, project_id, llm)
    except Exception as exc:  # noqa: BLE001 - the comments are saved; only the drafts are missing
        session.rollback()
        res["drafted"], res["draft_error"] = 0, str(exc)[:300]
    return res


@router.post("/comments/{comment_id}/reply")
def reply(comment_id: uuid.UUID, body: ReplyIn, session: Session = Depends(get_session, scope="function")):
    c = _comment(session, comment_id)
    try:
        svc.send_reply(session, c, body.text, by=actor_name() or "manual")
    except svc.CommentError as exc:
        raise HTTPException(409, str(exc))
    return svc.as_dict(session, c)


@router.post("/comments/{comment_id}/retry")
def retry(comment_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Send a keyword rule's private message again after it failed (same trial code if one was issued)."""
    c = _comment(session, comment_id)
    if not svc.retry_rule(session, c):
        raise HTTPException(409, "هذا التعليق ليس رسالة قاعدة فشلت")
    return svc.as_dict(session, c)


@router.post("/projects/{project_id}/comments/cta-backfill")
def cta_backfill(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Add the standing call to action to the next few older posts now (instead of waiting for the worker)."""
    _project(session, project_id)
    return svc.backfill_cta(session, project_id) | {"state": svc.backfill_state(session, project_id)}


@router.post("/comments/{comment_id}/ignore")
def ignore(comment_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    c = _comment(session, comment_id)
    if c.status != "sent":
        c.status = "ignored"
        session.commit()
    return svc.as_dict(session, c)


@router.post("/comments/{comment_id}/reopen")
def reopen(comment_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    c = _comment(session, comment_id)
    if c.status == "ignored":
        c.status = "draft" if c.reply_text else "new"
        session.commit()
    return svc.as_dict(session, c)


@router.post("/projects/{project_id}/comment-rules", status_code=201)
def add_rule(project_id: uuid.UUID, body: RuleIn, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    r = CommentRule(project_id=project_id, **body.model_dump(exclude={"code_server", "code_key", "code_days", "code_tier"}))
    _code_settings(r, body.code_server, body.code_key, body.code_days, body.code_tier)
    session.add(r)
    session.commit()
    return _rule_dict(r, session)


@router.patch("/comment-rules/{rule_id}")
def edit_rule(rule_id: uuid.UUID, body: RulePatch, session: Session = Depends(get_session, scope="function")):
    r = _rule(session, rule_id)
    codes = {"code_server", "code_key", "code_days", "code_tier"}
    for k, v in body.model_dump(exclude_unset=True, exclude=codes).items():
        if v is not None or k == "content_item_id":
            setattr(r, k, v)
    _code_settings(r, body.code_server, body.code_key, body.code_days, body.code_tier)
    session.commit()
    return _rule_dict(r, session)


@router.delete("/comment-rules/{rule_id}", status_code=204)
def delete_rule(rule_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    session.delete(_rule(session, rule_id))
    session.commit()
