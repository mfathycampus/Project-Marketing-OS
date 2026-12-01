"""Who may see which project. Admins (and the open / legacy-password modes) see every project; reviewers and
editors only the projects they are members of (ProjectMember).

One check guards every API route (a dependency on each router, see main.py): it finds the project behind the ids
in the path or the query (project, post, publication, platform version, comment, comment rule, media item, studio
video) and answers 404 for a project the user is not on, so its existence is not revealed. Routes that take a
project in the request body call `require()` themselves; lists that span projects use `visible()`.
"""
import uuid

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import security

ALL = None  # visible(): every project
_IDS = ("project_id", "item_id", "pub_id", "variant_id", "comment_id", "rule_id", "mid", "vid")


def _unrestricted(p) -> bool:
    return p is None or p.via in ("open", "basic", "system") or p.role == "admin" or not p.id


def visible(session: Session) -> set[uuid.UUID] | None:
    """The project ids the current user may see, or ALL (None) when they see every project."""
    from app.models import ProjectMember

    p = security.current.get()
    if _unrestricted(p):
        return ALL
    return set(session.scalars(select(ProjectMember.project_id).where(ProjectMember.user_id == uuid.UUID(p.id))))


def can_see(session: Session, project_id) -> bool:
    allowed = visible(session)
    if allowed is ALL:
        return True
    try:
        return uuid.UUID(str(project_id)) in allowed
    except ValueError:
        return False


def require(session: Session, project_id) -> None:
    if project_id and not can_see(session, project_id):
        raise HTTPException(404, "project not found")


def add_creator(session: Session, project_id) -> None:
    """Whoever creates a project works on it (admins see everything anyway)."""
    from app.models import ProjectMember

    p = security.current.get()
    if not _unrestricted(p):
        session.add(ProjectMember(project_id=project_id, user_id=uuid.UUID(p.id)))


def _owner(session: Session, name: str, value: str):
    """The project behind an id: a UUID, "" when the id points at nothing (the route itself answers 404),
    "none" for media that belongs to no project (admins only), "global" for a studio video of no project."""
    from app.models import CommentRule, ContentItem, ContentVariant, Publication, SocialComment

    try:
        if name == "project_id":
            return uuid.UUID(value)
        if name == "mid":
            from app.media.library import get_library

            return get_library().get(value).get("project_id") or "none"
        if name == "vid":
            from app.studio.service import get_studio

            return (get_studio().get(value).get("spec") or {}).get("project_id") or "global"
        key = uuid.UUID(value)
        q = {"item_id": select(ContentItem.project_id).where(ContentItem.id == key),
             "pub_id": select(Publication.project_id).where(Publication.id == key),
             "variant_id": select(ContentItem.project_id).join(
                 ContentVariant, ContentVariant.content_item_id == ContentItem.id).where(ContentVariant.id == key),
             "comment_id": select(SocialComment.project_id).where(SocialComment.id == key),
             "rule_id": select(CommentRule.project_id).where(CommentRule.id == key)}[name]
        return session.scalar(q) or ""
    except (ValueError, LookupError, KeyError):
        return ""


def guard(request: Request) -> None:
    """Runs before every API route (main.py adds it to each router)."""
    if _unrestricted(security.current.get()):
        return
    found = [(k, str(v)) for k, v in request.path_params.items() if k in _IDS]
    if request.query_params.get("project_id"):
        found.append(("project_id", request.query_params["project_id"]))
    if not found:
        return
    from app import db

    with db.SessionLocal() as session:
        allowed = visible(session)
        for name, value in found:
            owner = _owner(session, name, value)
            if owner in ("", "global"):
                continue
            if owner == "none" or uuid.UUID(str(owner)) not in allowed:
                raise HTTPException(404, "not found")
