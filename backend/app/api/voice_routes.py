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
def studio(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    mode = vs.voice_mode(session, project_id)
    return {"mode": mode, "queue": vs.queue(session, project_id) if mode in ("mine", "clone") else [],
            "questions": vs.next_questions(session, project_id, n=len(vs.QUESTIONS)),
            "notes": [vs.note_dict(n) for n in session.query(vs.VoiceNote).filter(
                vs.VoiceNote.project_id == project_id, ~vs.VoiceNote.question_key.startswith(vs.TRAIN))
                .order_by(vs.VoiceNote.created_at.desc()).limit(50)],
            "clone": _clone_info(session, project_id)}


def _clone_info(session: Session, project_id) -> dict:
    ready, why = vs.clone_ready(session, project_id)
    refs = vs.references(session, project_id)
    st = vs.clone_settings(project_id)
    return {"ready": ready, "why": why, "has_model": bool(vs.model_path(project_id)),
            "reference": refs[0] if refs else None, "pronunciations": st.get("pronunciations") or {}}


@router.post("/content-items/{item_id}/voice-takes/{index}")
async def record_line(item_id: uuid.UUID, index: int, file: UploadFile = File(...),
                      session: Session = Depends(get_session, scope="function")):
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
def play_line(item_id: uuid.UUID, index: int, session: Session = Depends(get_session, scope="function")):
    item = _item(session, item_id)
    paths = vs.take_paths(item)
    if not 0 <= index < len(paths) or not paths[index]:
        raise HTTPException(404, "لا يوجد تسجيل لهذا السطر")
    return Response(open(paths[index], "rb").read(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/content-items/{item_id}/voice-takes/{index}", status_code=204)
def delete_line(item_id: uuid.UUID, index: int, session: Session = Depends(get_session, scope="function")):
    vs.delete_take(session, _item(session, item_id), index)


@router.post("/projects/{project_id}/voice/notes")
async def answer(project_id: uuid.UUID, question_key: str = Form(...), file: UploadFile = File(...),
                 session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    try:
        note = vs.save_answer(session, project_id, question_key, await _read(file))
    except vs.VoiceError as exc:
        raise HTTPException(422, str(exc))
    return vs.note_dict(note)


class NoteText(BaseModel):
    transcript: str = Field(max_length=5000)


@router.patch("/projects/{project_id}/voice/notes/{note_id}")
def edit_note(project_id: uuid.UUID, note_id: uuid.UUID, body: NoteText, session: Session = Depends(get_session, scope="function")):
    try:
        n = vs.get_note(session, project_id, note_id)
    except LookupError:
        raise HTTPException(404, "not found")
    n.transcript = body.transcript.strip()
    session.commit()
    return vs.note_dict(n)


@router.get("/projects/{project_id}/voice/notes/{note_id}/audio")
def note_audio(project_id: uuid.UUID, note_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    try:
        n = vs.get_note(session, project_id, note_id)
    except LookupError:
        raise HTTPException(404, "not found")
    return Response(LocalStorage().get(n.storage_key), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/projects/{project_id}/voice/notes/{note_id}", status_code=204)
def delete_note(project_id: uuid.UUID, note_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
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


# ---------------------------------------------------------------- training and the generated voice
@router.get("/projects/{project_id}/voice/training")
def training(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    return vs.training_status(session, project_id)


@router.post("/projects/{project_id}/voice/training/{index}")
async def record_training(project_id: uuid.UUID, index: int, file: UploadFile = File(...),
                          session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    try:
        n = vs.save_training(session, project_id, index, await _read(file))
    except vs.VoiceError as exc:
        raise HTTPException(422, str(exc))
    return {"index": index, "ms": n.duration_ms, "id": str(n.id)}


@router.get("/projects/{project_id}/voice/training/{index}/audio")
def training_audio(project_id: uuid.UUID, index: int, session: Session = Depends(get_session, scope="function")):
    sentences = vs.training_sentences(session, project_id)
    key = sentences[index][0] if 0 <= index < len(sentences) else ""
    n = session.query(vs.VoiceNote).filter(vs.VoiceNote.project_id == project_id,
                                           vs.VoiceNote.question_key == key).one_or_none()
    if n is None:
        raise HTTPException(404, "not recorded")
    return Response(LocalStorage().get(n.storage_key), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.get("/projects/{project_id}/voice/dataset.zip")
def dataset(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    try:
        data = vs.dataset_zip(session, project_id)
    except vs.VoiceError as exc:
        raise HTTPException(422, str(exc))
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="my-voice-dataset.zip"'})


@router.post("/projects/{project_id}/voice/model")
async def upload_model(project_id: uuid.UUID, file: UploadFile = File(...), session: Session = Depends(get_session, scope="function")):
    """The weights trained on his voice (tools/train_my_voice.ipynb -> model_mine.pt), streamed to disk."""
    _project(session, project_id)
    dest = LocalStorage()._path(f"voice/{project_id}/model_mine.pt")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    size = 0
    with open(tmp, "wb") as out:
        while chunk := await file.read(8 * 1024 * 1024):
            size += len(chunk)
            if size > 3 * 1024 ** 3:
                out.close()
                tmp.unlink(missing_ok=True)
                raise HTTPException(413, "الملف أكبر من 3 جيجا")
            out.write(chunk)
    with open(tmp, "rb") as f:
        head = f.read(4)
    if size < 10 * 1024 * 1024 or head[:2] != b"PK":  # torch checkpoints are zip files of tens of MB or more
        tmp.unlink(missing_ok=True)
        raise HTTPException(422, "ده مش ملف نموذج صوت (model_mine.pt) صحيح")
    tmp.replace(dest)
    return {"ok": True, "mb": round(size / 1024 ** 2)}


@router.delete("/projects/{project_id}/voice/model", status_code=204)
def delete_model(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    LocalStorage()._path(f"voice/{project_id}/model_mine.pt").unlink(missing_ok=True)


class CloneSettingsIn(BaseModel):
    pronunciations: dict[str, str] | None = None  # word -> how to say it (with diacritics)
    reference: str | None = None  # id of the recording to clone from


@router.put("/projects/{project_id}/voice/clone-settings")
def put_clone_settings(project_id: uuid.UUID, body: CloneSettingsIn, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    data = {k: v for k, v in body.model_dump().items() if v is not None}
    if "pronunciations" in data:
        data["pronunciations"] = {k.strip()[:40]: v.strip()[:60] for k, v in data["pronunciations"].items()
                                  if k.strip() and v.strip()}
    return vs.save_clone_settings(project_id, data)


class TryIn(BaseModel):
    text: str = Field(min_length=2, max_length=200)


@router.post("/projects/{project_id}/voice/try")
def try_voice(project_id: uuid.UUID, body: TryIn, session: Session = Depends(get_session, scope="function")):
    """Say one sentence in his generated voice, to hear it before switching the videos to it (~1 minute on CPU)."""
    from app.video import clone

    _project(session, project_id)
    ready, why = vs.clone_ready(session, project_id)
    if not ready:
        raise HTTPException(409, why)
    ref = vs.references(session, project_id)[0]
    st = vs.clone_settings(project_id)
    try:
        wav = clone.generate([body.text], str(LocalStorage()._path(ref["key"])), ref["text"], vs.model_path(project_id),
                             st.get("pronunciations") or {}, rate=vs.speaking_rate(session, project_id))[0]
    except clone.CloneError as exc:
        raise HTTPException(503, str(exc))
    if not wav:
        raise HTTPException(500, "تعذّر توليد الجملة")
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.get("/projects/{project_id}/voice/revoice")
def revoice_preview(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Which videos are not in his voice: the ones that will be redone, and the ones already published."""
    _project(session, project_id)
    return vs.revoice_plan(session, project_id)


@router.post("/projects/{project_id}/voice/revoice")
def revoice(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    try:
        return vs.revoice(session, project_id)
    except vs.VoiceError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/voice/notebook")
def notebook():
    """The training notebook to open in Google Colab (File -> Upload notebook)."""
    from pathlib import Path

    nb = Path(__file__).resolve().parents[3] / "tools" / "train_my_voice.ipynb"
    if not nb.is_file():
        raise HTTPException(404, "notebook missing")
    return Response(nb.read_bytes(), media_type="application/x-ipynb+json",
                    headers={"Content-Disposition": 'attachment; filename="train_my_voice.ipynb"'})
