"""Voice studio API: record the lines of video posts in your own voice, and answer questions by voice."""
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import voice_studio as vs
from app.db import get_session
from app.models import ContentItem, Project
from app.storage.local import LocalStorage

router = APIRouter()
MAX_UPLOAD = 25 * 1024 * 1024


def _project(session: Session, pid: uuid.UUID) -> Project:
    p = session.get(Project, pid)
    if p is None:
        raise HTTPException(404, "project not found")
    return p


def _item(session: Session, item_id: uuid.UUID) -> ContentItem:
    it = session.get(ContentItem, item_id)
    if it is None:
        raise HTTPException(404, "content item not found")
    return it


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "التسجيل كبير جدًا")
    return data


@router.get("/projects/{project_id}/voice")
def studio(project_id: uuid.UUID, session: Session = Depends(get_session)):
    _project(session, project_id)
    mode = vs.voice_mode(session, project_id)
    return {"mode": mode, "queue": vs.queue(session, project_id) if mode == "mine" else [],
            "questions": vs.next_questions(session, project_id, n=len(vs.QUESTIONS)),
            "notes": [vs.note_dict(n) for n in session.query(vs.VoiceNote).filter(
                vs.VoiceNote.project_id == project_id).order_by(vs.VoiceNote.created_at.desc()).limit(50)]}


@router.post("/content-items/{item_id}/voice-takes/{index}")
async def record_line(item_id: uuid.UUID, index: int, file: UploadFile = File(...),
                      session: Session = Depends(get_session)):
    item = _item(session, item_id)
    if item.status not in vs.WAITING + ("design_pending", "design_ready"):
        raise HTTPException(409, "المنشور ده عند الاعتماد أو اتعتمد: ارفضه الأول لو عايز تسجّل صوته من جديد")
    try:
        out = vs.save_take(session, item, index, await _read(file))
    except vs.VoiceError as exc:
        raise HTTPException(422, str(exc))
    if out["remaining"] == 0 and vs.voice_mode(session, item.project_id) == "mine":
        out["designing"] = vs.design_when_ready(session, item)  # designed (again) with the new recording
    return out


@router.get("/content-items/{item_id}/voice-takes/{index}")
def play_line(item_id: uuid.UUID, index: int, session: Session = Depends(get_session)):
    item = _item(session, item_id)
    paths = vs.take_paths(item)
    if not 0 <= index < len(paths) or not paths[index]:
        raise HTTPException(404, "لا يوجد تسجيل لهذا السطر")
    return Response(open(paths[index], "rb").read(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/content-items/{item_id}/voice-takes/{index}", status_code=204)
def delete_line(item_id: uuid.UUID, index: int, session: Session = Depends(get_session)):
    vs.delete_take(session, _item(session, item_id), index)


@router.post("/projects/{project_id}/voice/notes")
async def answer(project_id: uuid.UUID, question_key: str = Form(...), file: UploadFile = File(...),
                 session: Session = Depends(get_session)):
    _project(session, project_id)
    try:
        note = vs.save_answer(session, project_id, question_key, await _read(file))
    except vs.VoiceError as exc:
        raise HTTPException(422, str(exc))
    return vs.note_dict(note)


class NoteText(BaseModel):
    transcript: str = Field(max_length=5000)


@router.patch("/projects/{project_id}/voice/notes/{note_id}")
def edit_note(project_id: uuid.UUID, note_id: uuid.UUID, body: NoteText, session: Session = Depends(get_session)):
    try:
        n = vs.get_note(session, project_id, note_id)
    except LookupError:
        raise HTTPException(404, "not found")
    n.transcript = body.transcript.strip()
    session.commit()
    return vs.note_dict(n)


@router.get("/projects/{project_id}/voice/notes/{note_id}/audio")
def note_audio(project_id: uuid.UUID, note_id: uuid.UUID, session: Session = Depends(get_session)):
    try:
        n = vs.get_note(session, project_id, note_id)
    except LookupError:
        raise HTTPException(404, "not found")
    return Response(LocalStorage().get(n.storage_key), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/projects/{project_id}/voice/notes/{note_id}", status_code=204)
def delete_note(project_id: uuid.UUID, note_id: uuid.UUID, session: Session = Depends(get_session)):
    try:
        n = vs.get_note(session, project_id, note_id)
    except LookupError:
        raise HTTPException(404, "not found")
    try:
        LocalStorage()._path(n.storage_key).unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
    session.delete(n)
    session.commit()
