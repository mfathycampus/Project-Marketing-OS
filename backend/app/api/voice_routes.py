"""Voice studio API: record the lines of video posts in your own voice, and answer questions by voice."""
import re
import time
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
    if item.status not in vs.RERECORDABLE:
        raise HTTPException(409, "المنشور ده اتعتمد: ارفضه الأول لو عايز تسجّل صوته من جديد")
    try:
        out = vs.save_take(session, item, index, await _read(file))
    except vs.VoiceError as exc:
        raise HTTPException(422, str(exc))
    mine = vs.voice_mode(session, item.project_id) == "mine"
    if out["remaining"] == 0 and mine:
        out["designing"] = vs.design_when_ready(session, item)  # designed (again) with the new recording
    if mine:  # his other posts that were waiting only for this sentence are designed now too
        others = [session.get(ContentItem, uuid.UUID(i)) for i in out.get("shared_with", [])]
        out["also_designing"] = []
        for other in others:
            if other is not None and other.status in vs.WAITING and not vs.missing(other):
                try:
                    if vs.design_when_ready(session, other):
                        out["also_designing"].append(str(other.id))
                except Exception:  # noqa: BLE001 - his recording is saved; that post is designed on its next pass
                    vs.log.exception("design after shared take failed for %s", other.id)
    return out


@router.post("/content-items/{item_id}/voiceover")
async def upload_voiceover(item_id: uuid.UUID, file: UploadFile = File(...),
                           session: Session = Depends(get_session, scope="function")):
    """His own audio file for the whole video (in place of the current voice); the video is made again with it."""
    item = _item(session, item_id)
    try:
        vo = vs.save_voiceover(session, item, await _read(file), file.filename or "")
        vs.remake(session, item)
    except vs.VoiceError as exc:
        raise HTTPException(422 if item.status in vs.RERECORDABLE else 409, str(exc))
    return {"voiceover": vo, "status": item.status}


@router.get("/content-items/{item_id}/voiceover")
def play_voiceover(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    path = vs.voiceover_path(_item(session, item_id))
    if not path:
        raise HTTPException(404, "لا يوجد صوت مرفوع لهذا الفيديو")
    return Response(open(path, "rb").read(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/content-items/{item_id}/voiceover")
def delete_voiceover(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Back to the usual voice (generated or his recorded lines): the video is made again without the upload."""
    item = _item(session, item_id)
    try:
        if vs.delete_voiceover(session, item):
            vs.remake(session, item)
    except vs.VoiceError as exc:
        raise HTTPException(409, str(exc))
    return {"status": item.status}


@router.get("/projects/{project_id}/voice/jobs")
def voice_jobs(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """Where each video in his voice is: waiting, generating, done or failed (with why), plus the voice sample."""
    _project(session, project_id)
    sample = _try_status(project_id)
    return {"jobs": vs.jobs(session, project_id),
            "sample": {k: sample.get(k) for k in ("id", "status", "text", "error", "started")} if sample else None}


@router.post("/content-items/{item_id}/voice/retry")
def retry_voice_video(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    item = _item(session, item_id)
    try:
        vs.retry(session, item)
    except vs.VoiceError as exc:
        raise HTTPException(409, str(exc))
    return {"status": item.status}


@router.post("/content-items/{item_id}/voice/rerender")
def rerender_video(item_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """After he re-recorded some lines of a video waiting for approval: make it again with them."""
    item = _item(session, item_id)
    try:
        vs.rerender(session, item)
    except vs.VoiceError as exc:
        raise HTTPException(409, str(exc))
    return {"status": item.status}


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


TRY_STALE = 45 * 60  # a sample still "running" after this was lost (e.g. the server restarted mid-way)


def _try_key(project_id) -> str:
    return f"voice/{project_id}/try/current.json"


def _try_status(project_id) -> dict:
    import json

    try:
        st = json.loads(LocalStorage().get(_try_key(project_id)).decode("utf-8"))
    except (OSError, ValueError):
        return {}
    if st.get("status") == "running" and time.time() - st.get("started", 0) > TRY_STALE:
        st = {**st, "status": "error", "error": "التوليد وقف قبل ما يخلص؛ جرّب تاني"}
    return st


def _save_try(project_id, st: dict) -> dict:
    import json

    LocalStorage().put(_try_key(project_id), json.dumps(st, ensure_ascii=False).encode("utf-8"))
    return st


def _make_try(project_id, job_id: str, text: str) -> None:
    """In the background: one sentence in his generated voice (a few minutes on the server's CPU)."""
    from app import db
    from app.video import clone

    st = _try_status(project_id)
    try:
        with db.SessionLocal() as session:
            ref = vs.references(session, project_id)[0]
            rate = vs.speaking_rate(session, project_id)
        settings_ = vs.clone_settings(project_id)
        report: list[dict] = []
        wav = clone.generate([text], str(LocalStorage()._path(ref["key"])), ref["text"], vs.model_path(project_id),
                             settings_.get("pronunciations") or {}, rate=rate, fill=vs.clone_fill(project_id),
                             report=report)[0]
        vs.learn_fill(project_id, report)
        if not wav:
            raise clone.CloneError("تعذّر توليد الجملة")
        LocalStorage().put(f"voice/{project_id}/try/{job_id}.wav", wav)
        _save_try(project_id, {**st, "status": "done", "seconds": round(time.time() - st.get("started", time.time()))})
    except Exception as exc:  # noqa: BLE001 - the page shows why
        _save_try(project_id, {**st, "status": "error", "error": str(exc)[:300]})


@router.post("/projects/{project_id}/voice/try")
def try_voice(project_id: uuid.UUID, body: TryIn, session: Session = Depends(get_session, scope="function")):
    """Start saying one sentence in his generated voice, to hear it before switching the videos to it. Returns at
    once; the page polls GET .../voice/try/{id}. A second click while one is running gets the running one."""
    import threading

    _project(session, project_id)
    ready, why = vs.clone_ready(session, project_id)
    if not ready:
        raise HTTPException(409, why)
    cur = _try_status(project_id)
    if cur.get("status") == "running":
        return cur
    if re.fullmatch(r"[0-9a-f]{32}", cur.get("id", "")):  # only the latest sample is kept
        LocalStorage()._path(f"voice/{project_id}/try/{cur['id']}.wav").unlink(missing_ok=True)
    job_id = uuid.uuid4().hex
    st = _save_try(project_id, {"id": job_id, "status": "running", "text": body.text, "started": time.time()})
    threading.Thread(target=_make_try, args=(project_id, job_id, body.text), daemon=True).start()
    return st


@router.get("/projects/{project_id}/voice/try/{job_id}")
def try_status(project_id: uuid.UUID, job_id: str, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    st = _try_status(project_id)
    if st.get("id") != job_id:
        raise HTTPException(404, "التجربة دي مش موجودة")
    return {**st, "elapsed": round(time.time() - st.get("started", time.time()))}


@router.get("/projects/{project_id}/voice/try/{job_id}/audio")
def try_audio(project_id: uuid.UUID, job_id: str, session: Session = Depends(get_session, scope="function")):
    _project(session, project_id)
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404)
    try:
        data = LocalStorage().get(f"voice/{project_id}/try/{job_id}.wav")
    except OSError:
        raise HTTPException(404, "لسه ما خلصش")
    return Response(data, media_type="audio/wav", headers={"Cache-Control": "no-store"})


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
