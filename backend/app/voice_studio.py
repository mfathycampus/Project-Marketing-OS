"""Voice studio: the owner's own voice in the videos, and his own words in the posts.

Two things, one page ("صوتي"):

1. **Lines to record.** When a brand's video voice is "mine", every video post waits after generation: its scene
   lines appear in the voice studio, the owner records each one (phone or computer microphone), and as soon as the
   last line is in, the video is designed with his recordings as the voice-over — then it goes for approval and
   is scheduled like any other post. Editing a line asks for that line again (takes are keyed by the text).

2. **Questions.** The studio asks short questions about the business (a customer's problem, a real story, a
   tip, an objection...). Spoken answers are kept as audio and as text (automatic transcription when Whisper is
   installed, editable by hand), and the latest answers are given to campaign generation as the owner's own
   words, so posts use his real cases and his way of saying things.
"""
import hashlib
import logging
import subprocess
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BrandProfile, Campaign, ContentItem, VoiceNote
from app.storage.local import LocalStorage

log = logging.getLogger(__name__)
MAX_TAKE_SECONDS = 30
MAX_ANSWER_SECONDS = 240
WAITING = ("ai_generated", "draft")  # a video post waits for the owner's voice before it is designed

QUESTIONS = [
    ("customer_pain", "احكِ عن عميل حقيقي: إيه المشكلة اللي كان فيها قبل ما يستخدم منتجك؟"),
    ("before_after", "إيه الفرق اللي العميل بيحسه قبل وبعد؟ وصّفه بكلامك."),
    ("story", "احكِ موقف حصل معاك أو مع عميل يوضّح ليه المنتج ده مهم."),
    ("objection", "إيه أكثر اعتراض أو سؤال بيسأله الناس قبل ما يشتروا؟ وبترد عليه إزاي؟"),
    ("tip", "اعطِ نصيحة عملية سريعة لجمهورك، حتى لو مش عن المنتج مباشرة."),
    ("why_us", "ليه حد يختارك أنت بدل البدائل؟ قولها زي ما بتقولها لعميل قدامك."),
    ("how_to", "اشرح خطوات استخدام المنتج كأنك بتعلّم حد لأول مرة."),
    ("result", "إيه أكثر نتيجة فرحتك حققها عميل؟ بالأرقام لو تعرفها."),
    ("mistake", "إيه الغلط الشائع اللي بيقع فيه جمهورك، وإزاي يتجنبوه؟"),
    ("vision", "ليه بدأت المشروع ده؟ وإيه اللي عايز تغيّره؟"),
]


class VoiceError(ValueError):
    pass


# ---------------------------------------------------------------- audio
def to_wav(data: bytes, max_seconds: float) -> tuple[bytes, float]:
    """Any browser recording (webm/opus, mp4/aac, ogg, wav) -> clean mono WAV for the video voice track:
    the narration format, silence trimmed at both ends. Rejects empty or too-long recordings."""
    from app.video import voice
    from app.video.renderer import ffmpeg_exe

    if not data or len(data) < 800:
        raise VoiceError("التسجيل فاضي: جرّب تاني وتأكد إن المايك شغّال")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in"
        src.write_bytes(data)
        out = Path(tmp) / "out.wav"
        r = subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-i", str(src), "-ac", "1", "-ar", str(voice.RATE),
                            "-af", "highpass=f=70,afftdn=nf=-25", "-c:a", "pcm_s16le", str(out)],
                           capture_output=True, timeout=120)
        if r.returncode != 0 or not out.exists():
            raise VoiceError("تعذّر قراءة التسجيل: سجّل مرة أخرى")
        wav = voice.trim_silence(out.read_bytes())
    secs = voice.wav_seconds(wav)
    if secs < 0.4:
        raise VoiceError("التسجيل قصير جدًا أو صامت: سجّل الجملة كاملة")
    if secs > max_seconds:
        raise VoiceError(f"التسجيل أطول من {int(max_seconds)} ثانية: اختصر")
    return wav, secs


# ---------------------------------------------------------------- lines to record
def voice_mode(session: Session, project_id) -> str:
    brand = session.scalar(select(BrandProfile).where(BrandProfile.project_id == project_id))
    return getattr(brand, "video_voice", "auto") or "auto"


def line_key(text: str) -> str:
    return hashlib.sha1(text.replace("*", "").strip().encode()).hexdigest()[:16]


def lines_for(item: ContentItem) -> list[str]:
    """The scene lines the video will show (and the owner reads), in order, without the emphasis marks."""
    from app.designs.registry import build_values
    from app.video.renderer import scenes_for

    d = item.design or {}
    values = build_values(d.get("template_key") or "offer_square", item.headline, item.cta, d.get("fields") or {})
    return [s.replace("*", "").strip() for s in scenes_for(values.get("headline", ""), values.get("description", ""),
                                                          values.get("price", ""), item.cta, d.get("video_scenes"))]


def takes_of(item: ContentItem) -> dict:
    return dict((item.design or {}).get("voice_takes") or {})


def missing(item: ContentItem) -> list[int]:
    takes = takes_of(item)
    return [i for i, t in enumerate(lines_for(item)) if line_key(t) not in takes]


def take_paths(item: ContentItem, storage: LocalStorage | None = None) -> list[str]:
    """Per scene: the file of the owner's recording of that exact line, or "" (that scene stays silent)."""
    storage = storage or LocalStorage()
    takes = takes_of(item)
    out = []
    for text in lines_for(item):
        t = takes.get(line_key(text))
        path = storage._path(t["key"]) if t else None
        out.append(str(path) if path and path.is_file() else "")
    return out


def needs_voice(session: Session, item: ContentItem) -> bool:
    return item.media_type == "video" and voice_mode(session, item.project_id) == "mine" and bool(missing(item))


def save_take(session: Session, item: ContentItem, index: int, data: bytes,
              storage: LocalStorage | None = None) -> dict:
    lines = lines_for(item)
    if not 0 <= index < len(lines):
        raise VoiceError("رقم السطر غير صحيح")
    wav, secs = to_wav(data, MAX_TAKE_SECONDS)
    storage = storage or LocalStorage()
    k = line_key(lines[index])
    key = f"voice/{item.project_id}/{item.id}/{k}.wav"
    storage.put(key, wav)
    takes = takes_of(item)
    takes[k] = {"key": key, "ms": int(secs * 1000), "line": lines[index]}
    item.design = {**(item.design or {}), "voice_takes": takes}
    session.commit()
    return {"index": index, "ms": int(secs * 1000), "remaining": len(missing(item))}


def delete_take(session: Session, item: ContentItem, index: int) -> None:
    lines = lines_for(item)
    if 0 <= index < len(lines):
        takes = takes_of(item)
        takes.pop(line_key(lines[index]), None)
        item.design = {**(item.design or {}), "voice_takes": takes}
        session.commit()


def design_when_ready(session: Session, item: ContentItem) -> bool:
    """All lines are in: queue the video's design (the worker renders it with the owner's voice)."""
    if missing(item) or item.status not in WAITING + ("design_ready",):
        return False
    from app.content.service import move
    from app.content.state_machine import ContentStatus as S
    from app.designs.factory import get_design_provider
    from app.designs.service import DesignService

    if item.status == "draft":
        move(session, item, S.AI_GENERATED, "voice recorded")
        session.commit()
    DesignService(session, get_design_provider(session)).enqueue(item.id, force=True)
    return True


def queue(session: Session, project_id) -> list[dict]:
    """Video posts of this project that are waiting for (or have) the owner's recordings, newest first."""
    items = session.scalars(select(ContentItem).join(Campaign, Campaign.id == ContentItem.campaign_id).where(
        ContentItem.project_id == project_id, ContentItem.media_type == "video",
        ContentItem.status.in_(WAITING + ("design_pending", "design_ready", "pending_approval")))
        .order_by(ContentItem.planned_date.asc().nulls_last(), ContentItem.created_at.desc())).all()
    out = []
    for it in items:
        takes, lines = takes_of(it), lines_for(it)
        rows = [{"index": i, "text": t, "recorded": line_key(t) in takes,
                 "ms": (takes.get(line_key(t)) or {}).get("ms", 0)} for i, t in enumerate(lines)]
        if it.status not in WAITING and not takes:
            continue  # designed before the owner's voice was switched on: not this studio's business
        out.append({"id": str(it.id), "headline": it.headline, "platform": it.platform, "status": it.status,
                    "date": it.planned_date.isoformat() if it.planned_date else None, "lines": rows,
                    "remaining": sum(not r["recorded"] for r in rows)})
    return out


# ---------------------------------------------------------------- questions
def next_questions(session: Session, project_id, n: int = 3) -> list[dict]:
    """Questions not answered yet first (then the least answered), so every session brings something new."""
    counts: dict[str, int] = {}
    for (k,) in session.execute(select(VoiceNote.question_key).where(VoiceNote.project_id == project_id)):
        counts[k] = counts.get(k, 0) + 1
    ranked = sorted(QUESTIONS, key=lambda q: (counts.get(q[0], 0), QUESTIONS.index(q)))
    return [{"key": k, "text": t, "answered": counts.get(k, 0)} for k, t in ranked[:n]]


def save_answer(session: Session, project_id, question_key: str, data: bytes,
                storage: LocalStorage | None = None) -> VoiceNote:
    question = dict(QUESTIONS).get(question_key, "")
    wav, secs = to_wav(data, MAX_ANSWER_SECONDS)
    storage = storage or LocalStorage()
    note = VoiceNote(project_id=project_id, question_key=question_key[:40], question=question,
                     storage_key="", duration_ms=int(secs * 1000))
    session.add(note)
    session.flush()
    note.storage_key = f"voice/{project_id}/notes/{note.id}.wav"
    storage.put(note.storage_key, wav)
    note.transcript = transcribe_quietly(storage._path(note.storage_key))
    session.commit()
    return note


def transcribe_quietly(path: Path) -> str:
    """Text of a recording when local transcription (faster-whisper) is installed; "" otherwise (typed by hand)."""
    from app.video import transcribe

    if not transcribe.available():
        return ""
    try:
        words = transcribe.transcribe(str(path))
    except Exception:  # noqa: BLE001 - the audio is kept; the text can be typed
        log.exception("transcription failed for %s", path)
        return ""
    return " ".join(w[2] for w in words).strip()


def notes_text(session: Session, project_id, limit: int = 8) -> str:
    """The owner's latest spoken answers, for the campaign prompt."""
    rows = session.scalars(select(VoiceNote).where(VoiceNote.project_id == project_id, VoiceNote.transcript != "")
                           .order_by(VoiceNote.created_at.desc()).limit(limit)).all()
    if not rows:
        return ""
    return ("<owner_voice_notes>\n" + "\n".join(f"- ({n.question}) {n.transcript[:700]}" for n in rows)
            + "\n</owner_voice_notes>")


def note_dict(n: VoiceNote) -> dict:
    return {"id": str(n.id), "question_key": n.question_key, "question": n.question, "duration_ms": n.duration_ms,
            "transcript": n.transcript, "created_at": n.created_at.isoformat() if n.created_at else None}


def get_note(session: Session, project_id, note_id: uuid.UUID) -> VoiceNote:
    n = session.get(VoiceNote, note_id)
    if n is None or n.project_id != project_id:
        raise LookupError("voice note not found")
    return n
