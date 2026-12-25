import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.media.library import MediaError, MediaLibrary, clear_references, get_library, references
from app.models import Project

router = APIRouter(prefix="/media")


class MediaPatch(BaseModel):
    description: str | None = Field(default=None, max_length=300)
    feature: str | None = Field(default=None, max_length=80)  # "" clears the feature; omitted = keep
    status: Literal["active", "hold"] | None = None  # hold = kept in the library, never picked automatically
    focus: list[float] | None = Field(default=None, min_length=2, max_length=2)  # [x, y] in 0..1
    clear_focus: bool = False
    project_id: uuid.UUID | None = None  # move to this project (with move_project=true; null = unassigned)
    move_project: bool = False


def _project_id(session: Session, project_id: uuid.UUID | None) -> str | None:
    from app.security.projects import can_see, visible

    if project_id is None:
        if visible(session) is not None:  # unassigned media is the admins' to sort out
            raise HTTPException(422, "اختار المشروع")
        return None
    if not can_see(session, project_id):
        raise HTTPException(404, "project not found")
    p = session.get(Project, project_id)
    if p is None or p.status == "deleted":
        raise HTTPException(404, "project not found")
    return str(project_id)


@router.get("")
def list_media(project_id: uuid.UUID | None = None, unassigned: bool = False,
               feature: str | None = None, status: Literal["active", "hold"] | None = None,
               lib: MediaLibrary = Depends(get_library), session: Session = Depends(get_session, scope="function")):
    """One project's media (?project_id=...), the unassigned items (?unassigned=true), or everything;
    optionally only one ?feature=... and/or ?status=active|hold."""
    from app.security.projects import visible

    allowed = visible(session)
    if allowed is not None and project_id is None:  # not an admin: everything = the media of their projects
        return [] if unassigned else [m for m in lib.list(feature=feature, status=status)
                                       if m.get("project_id") in {str(a) for a in allowed}]
    return lib.list(project_id=_project_id(session, project_id), unassigned=unassigned,
                    feature=feature, status=status)


@router.post("", status_code=201)
def upload(file: UploadFile = File(...), description: str = Form(""), project_id: uuid.UUID | None = Form(None),
           feature: str = Form("", max_length=80), status: Literal["active", "hold"] = Form("active"),
           lib: MediaLibrary = Depends(get_library), session: Session = Depends(get_session, scope="function")):
    # sync on purpose: runs in the thread pool, and the upload is copied to disk in chunks (never read whole)
    pid = _project_id(session, project_id)
    try:
        return lib.add_stream(file.filename or "", file.file, description, project_id=pid, feature=feature, status=status)
    except MediaError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.patch("/{mid}")
def update(mid: str, body: MediaPatch, lib: MediaLibrary = Depends(get_library), session: Session = Depends(get_session, scope="function")):
    extra = {"project_id": _project_id(session, body.project_id)} if body.move_project else {}
    try:
        return lib.update(mid, body.description, body.focus, body.clear_focus, feature=body.feature, status=body.status, **extra)
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc
    except MediaError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/{mid}", status_code=204)
def delete(mid: str, force: bool = False, lib: MediaLibrary = Depends(get_library),
           session: Session = Depends(get_session, scope="function")):
    try:
        lib.get(mid)
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc
    refs = references(session, mid)
    if refs and not force:
        # still used by a logo or a post: block by default, let the caller confirm and force the unlink
        raise HTTPException(409, {
            "message": "هذه اللقطة مستخدمة في شعار مشروع أو منشور؛ أعد المحاولة بتأكيد الحذف لإزالتها من كل مكان.",
            "references": refs,
        })
    if refs:
        clear_references(session, mid)
        session.commit()
    lib.delete(mid)
    return Response(status_code=204)


@router.get("/{mid}/file")
def media_file(mid: str, lib: MediaLibrary = Depends(get_library)):
    try:
        return FileResponse(lib.file(mid))
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc


@router.get("/{mid}/poster")
def media_poster(mid: str, lib: MediaLibrary = Depends(get_library)):
    try:
        return FileResponse(lib.poster(mid), media_type="image/jpeg")
    except LookupError as exc:
        raise HTTPException(404, "media not found") from exc
