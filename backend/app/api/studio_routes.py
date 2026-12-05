import json
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.provider import LLMProvider
from app.api.insights_routes import MetricsIn
from app.api.routes import get_llm
from app.db import get_session
from app.insights import lessons
from app.studio import service as st

router = APIRouter(prefix="/studio")


class ScriptIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=4000)
    aspect: str = "9:16"
    length: str = "medium"
    project_id: str = Field(default="", max_length=40)  # use this project's media library


@router.get("/options")
def options(project_id: str = ""):
    return st.options(project_id)


def _require(project_id: str) -> None:
    """A project named in the request body: only one the user works on."""
    if project_id:
        from app import db
        from app.security.projects import require

        with db.SessionLocal() as session:
            require(session, project_id)


def _project_video_template(project_id: str) -> str:
    """Use a project's saved template for regular Studio videos; projectless videos stay classic."""
    if not project_id:
        return "classic"
    from app import db
    from app.models import Project

    try:
        project_uuid = uuid.UUID(project_id)
    except ValueError as exc:
        raise HTTPException(422, "معرّف المشروع غير صالح") from exc
    with db.SessionLocal() as session:
        project = session.get(Project, project_uuid)
        if project is None:
            raise HTTPException(404, "project not found")
        return getattr(project.brand_profile, "video_template", "classic") or "classic"


@router.post("/script")
def write_script(body: ScriptIn, llm: LLMProvider = Depends(get_llm)):
    _require(body.project_id)
    try:
        return st.write_script(llm, body.prompt, body.aspect, body.length, body.project_id)
    except st.StudioError as exc:
        raise HTTPException(502, str(exc)) from exc


class TalkIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=4000)
    seconds: int = Field(default=30, ge=10, le=180)


@router.post("/ugc/script")
def talk_script(body: TalkIn, llm: LLMProvider = Depends(get_llm)):
    """A teleprompter script to read on camera."""
    try:
        return st.write_talk_script(llm, body.prompt, body.seconds)
    except st.StudioError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/ugc", status_code=201)
def create_ugc(file: UploadFile = File(...), options: str = Form("{}"), llm: LLMProvider = Depends(get_llm),
               studio: st.Studio = Depends(st.get_studio)):
    """Upload a video of yourself talking -> transcription, jump cuts, captions, overlays, end card."""
    try:
        spec = st.UgcSpec.model_validate(json.loads(options or "{}"))
    except ValueError as exc:
        raise HTTPException(422, f"خيارات غير صالحة: {exc}") from exc
    _require(spec.project_id)
    try:
        return studio.create_ugc(spec, file.filename or "", file.file, llm)
    except st.StudioError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/videos", status_code=201)
def create_video(body: st.VideoSpec, studio: st.Studio = Depends(st.get_studio)):
    _require(body.project_id)
    body = body.model_copy(update={"video_template": _project_video_template(body.project_id)})
    try:
        return studio.create(body)
    except st.StudioError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/videos")
def list_videos(studio: st.Studio = Depends(st.get_studio)):
    from app import db
    from app.security.projects import visible

    with db.SessionLocal() as session:
        allowed = visible(session)
    videos = studio.list()
    if allowed is None:
        return videos
    mine = {str(a) for a in allowed}  # a video made for a project only shows to that project's people
    return [v for v in videos if not (v.get("spec") or {}).get("project_id") or v["spec"]["project_id"] in mine]


@router.get("/videos/{vid}")
def get_video(vid: str, studio: st.Studio = Depends(st.get_studio)):
    try:
        return studio.get(vid)
    except LookupError as exc:
        raise HTTPException(404, "video not found") from exc


@router.delete("/videos/{vid}", status_code=204)
def delete_video(vid: str, studio: st.Studio = Depends(st.get_studio)):
    try:
        studio.delete(vid)
    except LookupError as exc:
        raise HTTPException(404, "video not found") from exc
    except st.StudioError as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(status_code=204)


@router.put("/videos/{vid}/metrics")
def set_metrics(vid: str, body: MetricsIn, studio: st.Studio = Depends(st.get_studio)):
    try:
        return studio.set_metrics(vid, body.model_dump(exclude_unset=True))
    except LookupError as exc:
        raise HTTPException(404, "video not found") from exc
    except st.StudioError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/lessons")
def get_lessons(session: Session = Depends(get_session, scope="function")):
    return {"lessons": lessons.out(lessons.latest(session, None))}


@router.post("/lessons")
def make_lessons(llm: LLMProvider = Depends(get_llm), session: Session = Depends(get_session, scope="function"),
                 studio: st.Studio = Depends(st.get_studio)):
    try:
        return studio.lessons(llm, session)
    except lessons.LessonsError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/videos/{vid}/preview")
def preview(vid: str, studio: st.Studio = Depends(st.get_studio)):
    try:
        return FileResponse(studio.master(vid), media_type="video/mp4")
    except LookupError as exc:
        raise HTTPException(404, "video not found") from exc
    except st.StudioError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/videos/{vid}/export")
def export(vid: str, format: str = "mp4", quality: str = "1080p", studio: st.Studio = Depends(st.get_studio)):
    try:
        path = studio.export(vid, format, quality)
        title = studio.get(vid)["title"]
    except LookupError as exc:
        raise HTTPException(404, "video not found") from exc
    except st.StudioError as exc:
        raise HTTPException(422, str(exc)) from exc
    safe = "".join(c for c in title if c.isalnum() or c in " -_").strip() or "video"
    name = f"{safe}.{format}" if format == "srt" else f"{safe} {quality}.{format}"
    return FileResponse(path, media_type=st.MIME[format], filename=name)
