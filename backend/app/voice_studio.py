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
import re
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
MAX_VOICEOVER_SECONDS = 180
MAX_ANSWER_SECONDS = 240
WAITING = ("ai_generated", "draft")  # a video post waits for the owner's voice before it is designed
TRAIN = "train:"  # voice notes whose key starts so are training recordings (read sentences), not answers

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
    """The scene lines the video will show (and the owner reads), in order, without the emphasis marks.

    Read straight from the post's fields, never through the design template's validation: an old or
    manual video post may lack a field the template requires (e.g. no cta), and that must not break
    the voice lines or the revoice plan. The template is still validated where it belongs — when the
    design itself is drawn — and refused there with a clear message."""
    from app.video.renderer import scenes_for

    d = item.design or {}
    fields = {str(k).lower(): str(v) for k, v in (d.get("fields") or {}).items() if v is not None}
    headline = (fields.get("headline") or item.headline or "").strip()[:60]
    description = (fields.get("description") or "").strip()[:140]
    price = (fields.get("price") or "").strip()[:30]
    cta = (fields.get("cta") or item.cta or "").strip()
    return [s.replace("*", "").strip() for s in scenes_for(headline, description, price, cta,
                                                          d.get("video_scenes"))]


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


def needs_claude_voice(session: Session, item: ContentItem) -> bool:
    """Muse mode: the video waits for Muse's own voiceover; it is never rendered
    with the automatic TTS voice and nobody uploads audio by hand (Muse polls the
    integration voice-jobs endpoint, synthesizes, and attaches it)."""
    if item.media_type != "video" or voice_mode(session, item.project_id) != "muse":
        return False
    # Any voice-over already on the card satisfies the wait, however it got there:
    # Muse may attach it through the integration API (source="muse") or it may be
    # uploaded from the post card itself (no source recorded). Requiring the
    # source tag left an uploaded, playable voice invisible here, so the banner
    # stayed and every design attempt was refused.
    return not voiceover_path(item)


def claude_voice_blocker(session: Session, item: ContentItem) -> str:
    """Why this video must not be approved/scheduled/published in Muse mode, or "".

    The render gate alone is not enough: a video rendered before the project
    switched to Muse voice (edge-tts), or whose voice-over was attached after
    the render without a remake, could still be approved and published. The
    render stamps design.rendered_voice with what actually spoke; a legacy
    render with no stamp passes only when a voice-over file is on the card
    (the Jan 1 video: rendered from the uploaded Muse file before stamping
    existed), never on the automatic TTS metadata shown elsewhere."""
    if item.media_type != "video" or voice_mode(session, item.project_id) != "muse":
        return ""
    if ((item.design or {}).get("manual") or {}).get("finished"):
        return ""  # finished file from the media library / Muse upload: its voice is baked in, nothing to render
    vo = voiceover_of(item)
    if not vo.get("key") or not voiceover_path(item):
        return "الفيديو بانتظار صوت Muse: لا يُعتمد ولا يُجدول ولا يُنشر بصوت آلي"
    rendered = (item.design or {}).get("rendered_voice") or {}
    if rendered and not (rendered.get("kind") == "voiceover" and rendered.get("key") == vo["key"]):
        return "نسخة الفيديو الحالية لم تُنتج بصوت Muse المثبّت: أعد إنتاجها قبل الاعتماد أو الجدولة أو النشر"
    return ""


def needs_voice(session: Session, item: ContentItem) -> bool:
    if item.media_type != "video" or voice_mode(session, item.project_id) != "mine":
        return False
    if voiceover_path(item):  # one uploaded audio for the whole video: no line is waiting for him
        return False
    if missing(item):
        adopt_recorded(session, item)  # a line he already recorded for another post is not asked again
    return bool(missing(item))


# ---------------------------------------------------------------- his recordings, shared by every post
_PUNCT = re.compile(r"[^\w\s]|_", re.UNICODE)


def bank_key(text: str) -> str:
    """The words of a line, spelled one way: the same sentence in two posts matches even when one has a
    diacritic, an emphasis mark or other punctuation the other does not."""
    from app.ai.orchestrator import normalize_ar

    return " ".join(_PUNCT.sub(" ", normalize_ar((text or "").replace("*", ""))).split())


def voice_bank(session: Session, project_id, storage: LocalStorage | None = None,
               exclude_item=None) -> dict[str, dict]:
    """Every line he recorded himself in this project (video lines and training sentences), keyed by bank_key;
    when he read one sentence more than once, the newest recording wins. Generated ("auto") takes and copies
    of his takes are never a source."""
    storage = storage or LocalStorage()
    found: dict[str, tuple[float, dict]] = {}

    def offer(text: str, key: str, ms: int) -> None:
        k = bank_key(text)
        if not k or not key or not ms or ms > MAX_TAKE_SECONDS * 1000:
            return
        p = storage._path(key)
        if not p.is_file():
            return
        mtime = p.stat().st_mtime
        if k not in found or mtime > found[k][0]:
            found[k] = (mtime, {"key": key, "ms": ms, "line": text})

    for it in session.scalars(select(ContentItem).where(ContentItem.project_id == project_id,
                                                        ContentItem.media_type.in_(("video", "image")))):
        if exclude_item is not None and it.id == exclude_item:
            continue
        for t in takes_of(it).values():
            if not t.get("auto") and not t.get("copy") and t.get("line"):
                offer(t["line"], t.get("key", ""), int(t.get("ms") or 0))
    for n in session.scalars(select(VoiceNote).where(VoiceNote.project_id == project_id,
                                                     VoiceNote.question_key.startswith(TRAIN))):
        offer(n.transcript or "", n.storage_key, n.duration_ms or 0)
    return {k: v for k, (_, v) in found.items()}


def adopt_recorded(session: Session, item: ContentItem, storage: LocalStorage | None = None,
                   bank: dict | None = None, commit: bool = True) -> int:
    """Give this video every line he already recorded elsewhere in the project (another post, a training
    sentence): the recording is copied to this post (so deleting the other post never silences this one) and
    replaces a missing or generated take. His own takes on this post are never touched. Returns how many lines
    were filled."""
    if item.media_type != "video":
        return 0
    storage = storage or LocalStorage()
    takes = takes_of(item)
    todo = [t for t in lines_for(item) if (takes.get(line_key(t)) or {"auto": True}).get("auto")]
    if not todo:
        return 0
    bank = voice_bank(session, item.project_id, storage, exclude_item=item.id) if bank is None else bank
    adopted = 0
    for text in todo:
        src = bank.get(bank_key(text))
        if not src:
            continue
        try:
            wav = storage.get(src["key"])
        except OSError:
            continue
        k = line_key(text)
        key = f"voice/{item.project_id}/{item.id}/{k}.wav"
        storage.put(key, wav)
        takes[k] = {"key": key, "ms": src["ms"], "line": text, "copy": src["key"]}
        adopted += 1
    if adopted:
        item.design = {**(item.design or {}), "voice_takes": takes,
                       **({"voice_changed": True} if item.has_video else {})}
        if commit:
            session.commit()
    return adopted


def share_take(session: Session, item: ContentItem, storage: LocalStorage | None = None) -> list[ContentItem]:
    """After he recorded a line: every other open video post of the project that says the same line gets it
    too. Returns the posts that changed (callers design the ones whose lines are now all in)."""
    storage = storage or LocalStorage()
    bank = voice_bank(session, item.project_id, storage)
    changed = []
    for other in session.scalars(select(ContentItem).where(
            ContentItem.project_id == item.project_id, ContentItem.media_type == "video",
            ContentItem.id != item.id, ContentItem.status.in_(RERECORDABLE))):
        if adopt_recorded(session, other, storage, bank=bank, commit=False):
            changed.append(other)
    if changed:
        session.commit()
    return changed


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
    item.design = {**(item.design or {}), "voice_takes": takes, **({"voice_changed": True} if item.has_video else {})}
    session.commit()
    shared = share_take(session, item, storage)  # the same sentence in his other posts: his voice there too
    return {"index": index, "ms": int(secs * 1000), "remaining": len(missing(item)), "voice_changed": item.has_video,
            "shared_with": [str(o.id) for o in shared]}


def delete_take(session: Session, item: ContentItem, index: int) -> None:
    lines = lines_for(item)
    if 0 <= index < len(lines):
        takes = takes_of(item)
        takes.pop(line_key(lines[index]), None)
        item.design = {**(item.design or {}), "voice_takes": takes, **({"voice_changed": True} if item.has_video else {})}
        session.commit()


def design_when_ready(session: Session, item: ContentItem) -> bool:
    """All lines are in: queue the video's design (the worker renders it with the owner's voice)."""
    if missing(item) or item.status not in WAITING + ("design_ready",):
        return False
    from app.content.service import move
    from app.content.state_machine import ContentStatus as S
    from app.designs.factory import get_design_provider
    from app.designs.service import DesignService

    try:  # the status change and the design job are saved together (enqueue commits both), or neither is
        if item.status == "draft":
            move(session, item, S.AI_GENERATED, "voice recorded")
        DesignService(session, get_design_provider(session)).enqueue(item.id, force=True)
    except Exception:
        session.rollback()
        raise
    return True


RERECORDABLE = WAITING + ("design_pending", "design_ready", "pending_approval")


# ---------------------------------------------------------------- one uploaded audio for the whole video
def voiceover_of(item: ContentItem) -> dict:
    return dict((item.design or {}).get("voiceover") or {})


def voiceover_path(item: ContentItem, storage: LocalStorage | None = None) -> str:
    """The audio file he uploaded to replace the whole video's voice, or "" (the usual voice is used)."""
    vo = voiceover_of(item)
    if not vo.get("key"):
        return ""
    path = (storage or LocalStorage())._path(vo["key"])
    return str(path) if path.is_file() else ""


def save_voiceover(session: Session, item: ContentItem, data: bytes, filename: str = "",
                   storage: LocalStorage | None = None, source: str = "") -> dict:
    """Keep an audio file (mp3, m4a, wav, a phone recording...) as the voice of the whole video. The video is then
    made with it in place of the generated voice or the recorded lines, until he removes it."""
    if item.media_type != "video":
        raise VoiceError("المنشور ده صورة مش فيديو")
    if item.status not in RERECORDABLE:
        raise VoiceError("المنشور ده اتعتمد: ارفضه الأول لو عايز تغيّر صوته")
    wav, secs = to_wav(data, MAX_VOICEOVER_SECONDS)
    storage = storage or LocalStorage()
    digest = hashlib.sha1(wav).hexdigest()[:16]  # a new file is a new path: the video digest changes with it
    key = f"voice/{item.project_id}/{item.id}/voiceover-{digest}.wav"
    storage.put(key, wav)
    vo = {"key": key, "ms": int(secs * 1000), "name": (filename or "")[:120],
          **({"source": source} if source else {})}
    item.design = {**(item.design or {}), "voiceover": vo}
    session.commit()
    from app.insights.alerts import resolve_claude_voice_alerts

    resolve_claude_voice_alerts(session, item.project_id)  # the wait is over: no false banner
    return vo


def remake(session: Session, item: ContentItem) -> None:
    """Make the video again now (after its voice-over changed): one waiting for approval is withdrawn and comes
    back to approval by itself when the new video is ready."""
    from app.content.service import move
    from app.content.state_machine import ContentStatus as S
    from app.designs.factory import get_design_provider
    from app.designs.service import DesignService

    if item.status in ("design_ready", "pending_approval"):
        rerender(session, item)
        return
    if needs_voice(session, item):
        return  # still waiting for lines he records: designed when they are in
    try:
        if item.status == "draft":
            move(session, item, S.AI_GENERATED, "voice-over uploaded")
        DesignService(session, get_design_provider(session)).enqueue(item.id, force=True)
    except Exception as exc:
        session.rollback()
        log.exception("remake after voice-over failed for %s", item.id)
        raise VoiceError("تعذّر إعادة إنتاج الفيديو الآن: جرّب تاني بعد شوية") from exc


def delete_voiceover(session: Session, item: ContentItem) -> bool:
    if not voiceover_of(item):
        return False
    if item.status not in RERECORDABLE:
        raise VoiceError("المنشور ده اتعتمد: ارفضه الأول لو عايز تغيّر صوته")
    item.design = {k: v for k, v in (item.design or {}).items() if k != "voiceover"}
    session.commit()
    return True


def rerender(session: Session, item: ContentItem) -> None:
    """Make the video again with the lines as they are now (his new recordings; generated lines for the rest)
    and send it back for approval. Only before approval: an approved post is rejected first."""
    from app.content.service import move
    from app.content.state_machine import ContentStatus as S
    from app.designs.factory import get_design_provider
    from app.designs.service import DesignService

    if item.media_type != "video" or item.status not in ("design_ready", "pending_approval"):
        raise VoiceError("الفيديو ده مش في مرحلة تسمح بإعادة إنتاجه")
    try:  # withdrawn and queued in one transaction: a failed enqueue leaves it waiting for approval as it was
        if item.status == "pending_approval":
            move(session, item, S.DRAFT, "withdrawn: video made again with the owner's new recordings")
            move(session, item, S.AI_GENERATED, "video made again with the owner's new recordings")
        design = {k: v for k, v in (item.design or {}).items() if k != "voice_changed"}
        item.design = {**design, "resubmit": True}
        DesignService(session, get_design_provider(session)).enqueue(item.id, force=True)
    except VoiceError:
        session.rollback()
        raise
    except Exception as exc:
        session.rollback()
        log.exception("rerender failed for %s", item.id)
        raise VoiceError("تعذّر إعادة إنتاج الفيديو الآن: جرّب تاني بعد شوية") from exc


def queue(session: Session, project_id) -> list[dict]:
    """Video posts of this project that are waiting for (or have) the owner's recordings, newest first."""
    items = session.scalars(select(ContentItem).join(Campaign, Campaign.id == ContentItem.campaign_id).where(
        ContentItem.project_id == project_id, ContentItem.media_type == "video",
        ContentItem.status.in_(WAITING + ("design_pending", "design_ready", "pending_approval")))
        .order_by(ContentItem.planned_date.asc().nulls_last(), ContentItem.created_at.desc())).all()
    out = []
    bank = voice_bank(session, project_id) if items else {}
    adopted = False
    for it in items:
        adopted |= bool(adopt_recorded(session, it, bank=bank, commit=False))
        takes, lines = takes_of(it), lines_for(it)
        rows = [{"index": i, "text": t, "recorded": line_key(t) in takes,
                 "auto": bool((takes.get(line_key(t)) or {}).get("auto")),
                 "reused": bool((takes.get(line_key(t)) or {}).get("copy")),
                 "ms": (takes.get(line_key(t)) or {}).get("ms", 0)} for i, t in enumerate(lines)]
        if it.status not in WAITING and not takes:
            continue  # designed before the owner's voice was switched on: not this studio's business
        out.append({"id": str(it.id), "headline": it.headline, "platform": it.platform, "status": it.status,
                    "date": it.planned_date.isoformat() if it.planned_date else None, "lines": rows,
                    "remaining": sum(not r["recorded"] for r in rows),
                    "voice_changed": bool((it.design or {}).get("voice_changed"))})
    if adopted:
        session.commit()
    return out


def jobs(session: Session, project_id, limit: int = 30) -> list[dict]:
    """The latest video renders of this project in his voice, one row per post: where each one is (waiting,
    generating, done, failed), since when, how many tries, and why it failed. Failed ones can be retried."""
    from app.models import DesignJob

    rows = session.execute(select(DesignJob, ContentItem).join(ContentItem, ContentItem.id == DesignJob.content_item_id)
                           .where(ContentItem.project_id == project_id, ContentItem.media_type == "video")
                           .order_by(DesignJob.updated_at.desc()).limit(limit * 3)).all()
    out, seen = [], set()
    for job, item in rows:
        if item.id in seen:
            continue  # the latest job of each post is its state
        seen.add(item.id)
        takes = takes_of(item)
        out.append({"job_id": str(job.id), "item_id": str(item.id), "headline": item.headline,
                    "status": job.status, "item_status": item.status, "attempts": job.attempts,
                    "started": job.created_at.isoformat() if job.created_at else None,
                    "updated": job.updated_at.isoformat() if job.updated_at else None,
                    "error": (job.error or "")[:300] if job.status == "failed" else "",
                    "own": sum(1 for t in takes.values() if not t.get("auto")),
                    "generated": sum(1 for t in takes.values() if t.get("auto")),
                    "retry": job.status == "failed" and item.status in WAITING})
        if len(out) >= limit:
            break
    return out


def retry(session: Session, item: ContentItem) -> None:
    """A render that failed (e.g. a line could not be generated): try it again now."""
    from app.designs.factory import get_design_provider
    from app.designs.service import DesignService

    if item.media_type != "video" or item.status not in WAITING:
        raise VoiceError("الفيديو ده مش في حالة فشل تسمح بإعادة المحاولة")
    if needs_voice(session, item):
        raise VoiceError(f"باقي {len(missing(item))} سطور تسجّلها الأول")
    try:
        DesignService(session, get_design_provider(session)).enqueue(item.id, force=True)
    except Exception:
        session.rollback()
        raise


# ---------------------------------------------------------------- questions
def next_questions(session: Session, project_id, n: int = 3) -> list[dict]:
    """Questions not answered yet first (then the least answered), so every session brings something new."""
    counts: dict[str, int] = {}
    for (k,) in session.execute(select(VoiceNote.question_key).where(VoiceNote.project_id == project_id,
                                                                      ~VoiceNote.question_key.startswith(TRAIN))):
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
    rows = session.scalars(select(VoiceNote).where(VoiceNote.project_id == project_id, VoiceNote.transcript != "",
                                                   ~VoiceNote.question_key.startswith(TRAIN))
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


# ---------------------------------------------------------------- generated voice ("clone" mode)
from app.voice_training import SENTENCES  # noqa: E402

REF_MIN, REF_MAX, REF_BEST = 3.0, 8.0, 7.0  # a clean clip of a few seconds clones best; SILMA cuts anything
# over 8.05 s and then replaces our exact words with its own transcription of the cut
CLONE_VERSION = 2  # generated lines from an older engine setup are generated again (2: his pace, 32 steps)


def _settings_key(project_id) -> str:
    return f"voice/{project_id}/settings.json"


def clone_settings(project_id, storage: LocalStorage | None = None) -> dict:
    import json

    try:
        return json.loads((storage or LocalStorage()).get(_settings_key(project_id)).decode("utf-8"))
    except (OSError, ValueError):
        return {}


def save_clone_settings(project_id, data: dict, storage: LocalStorage | None = None) -> dict:
    import json

    cur = {**clone_settings(project_id, storage), **data}
    (storage or LocalStorage()).put(_settings_key(project_id), json.dumps(cur, ensure_ascii=False).encode("utf-8"))
    return cur


def model_path(project_id, storage: LocalStorage | None = None) -> str:
    """The owner's fine-tuned voice weights, when he uploaded them (tools/train_my_voice.ipynb)."""
    p = (storage or LocalStorage())._path(f"voice/{project_id}/model_mine.pt")
    return str(p) if p.is_file() else ""


def references(session: Session, project_id, storage: LocalStorage | None = None) -> list[dict]:
    """His own recordings whose exact words we know (read lines and training sentences), best clone source first:
    a few seconds long, closest to ~7 s."""
    storage = storage or LocalStorage()
    out = []
    for n in session.scalars(select(VoiceNote).where(VoiceNote.project_id == project_id,
                                                     VoiceNote.question_key.startswith(TRAIN))):
        out.append({"key": n.storage_key, "text": n.transcript, "ms": n.duration_ms, "id": f"note:{n.id}"})
    for it in session.scalars(select(ContentItem).where(ContentItem.project_id == project_id,
                                                        ContentItem.media_type == "video")):
        for k, t in takes_of(it).items():
            if not t.get("auto") and not t.get("copy") and t.get("line"):
                out.append({"key": t["key"], "text": t["line"], "ms": t.get("ms", 0), "id": f"take:{it.id}:{k}"})
    out = [r for r in out if REF_MIN * 1000 <= r["ms"] <= REF_MAX * 1000 and r["text"]
           and storage._path(r["key"]).is_file()]
    chosen = clone_settings(project_id, storage).get("reference")
    return sorted(out, key=lambda r: (r["id"] != chosen, abs(r["ms"] / 1000 - REF_BEST)))


def _model_tag(project_id, storage: LocalStorage | None = None) -> str:
    """Which weights generate his voice: a new upload starts its own record of how it behaves."""
    p = model_path(project_id, storage)
    if not p:
        return "base"
    st = Path(p).stat()
    return f"mine:{st.st_size}:{int(st.st_mtime)}"


def clone_fill(project_id, storage: LocalStorage | None = None) -> float | None:
    """The median share of its time the current model fills with speech, from the lines it made (None until seen)."""
    rec = clone_settings(project_id, storage).get("fill") or {}
    seen = (rec.get("seen") or []) if rec.get("model") == _model_tag(project_id, storage) else []
    return sorted(seen)[len(seen) // 2] if seen else None


def learn_fill(project_id, report: list[dict], storage: LocalStorage | None = None) -> None:
    """Keep the last 10 measurements the engine reported (clone.generate(report=...))."""
    new = [r["fill_seen"] for r in report if r.get("ok") and isinstance(r.get("fill_seen"), (int, float))
           and 0.1 <= r["fill_seen"] <= 5]
    if not new:
        return
    tag = _model_tag(project_id, storage)
    rec = clone_settings(project_id, storage).get("fill") or {}
    seen = (rec.get("seen") or []) if rec.get("model") == tag else []
    save_clone_settings(project_id, {"fill": {"model": tag, "seen": (seen + new)[-10:]}}, storage)


def speaking_rate(session: Session, project_id) -> float | None:
    """His own pace in letters per second (diacritics and spaces not counted), the median over his recordings:
    generated lines are sized to it. None until there are a few recordings to measure."""
    rates = []
    for n in session.scalars(select(VoiceNote).where(VoiceNote.project_id == project_id,
                                                     VoiceNote.question_key.startswith(TRAIN))):
        rates.append((n.transcript, n.duration_ms))
    for it in session.scalars(select(ContentItem).where(ContentItem.project_id == project_id,
                                                        ContentItem.media_type == "video")):
        rates += [(t.get("line"), t.get("ms", 0)) for t in takes_of(it).values()
                  if not t.get("auto") and not t.get("copy")]
    rates = sorted(sum(ch.isalpha() for ch in text) / (ms / 1000) for text, ms in rates
                   if text and ms and ms >= 1000 and not re.search(r"\d", text))
    if len(rates) < 3:
        return None
    return round(min(18.0, max(6.0, rates[len(rates) // 2])), 2)


def clone_ready(session: Session, project_id) -> tuple[bool, str]:
    from app.video import clone

    if not clone.available():
        return False, "محرك صوتك غير مثبت على السيرفر بعد (deploy/setup-voice-clone.sh)"
    if not references(session, project_id):
        return False, "سجّل جملة واحدة على الأقل (3 لـ 8 ثواني) من «تدريب صوتي» أو من سطور فيديو"
    return True, ""


def fill_clone_takes(session: Session, item: ContentItem, storage: LocalStorage | None = None, runner=None) -> int:
    """Generate, in the owner's voice, every line of this video he did not record himself. Kept as takes marked
    "auto" (keyed by the text, so a re-render does not generate again; recording the line replaces it)."""
    from app.video import clone

    storage = storage or LocalStorage()
    adopt_recorded(session, item, storage, commit=False)  # lines he already read for another post: his real voice
    lines = lines_for(item)
    takes = takes_of(item)
    stale = {k for k, t in takes.items() if t.get("auto") and t.get("v") != CLONE_VERSION}
    todo = [(i, t) for i, t in enumerate(lines) if line_key(t) not in takes or line_key(t) in stale]
    if not todo:
        return 0
    refs = references(session, item.project_id, storage)
    if not refs:
        raise clone.CloneError("مفيش تسجيل مرجعي لصوتك: سجّل جملة من «تدريب صوتي»")
    ref = refs[0]
    report: list[dict] = []
    wavs = clone.generate([t for _, t in todo], str(storage._path(ref["key"])), ref["text"],
                          model_path(item.project_id, storage),
                          clone_settings(item.project_id, storage).get("pronunciations") or {}, runner=runner,
                          rate=speaking_rate(session, item.project_id), fill=clone_fill(item.project_id, storage),
                          report=report)
    learn_fill(item.project_id, report, storage)
    from app.video import voice

    made, failed = 0, []
    for (i, t), wav in zip(list(todo), list(wavs) + [None] * (len(todo) - len(wavs))):
        k = line_key(t)
        if not wav:
            failed.append(t)
            if k in stale:  # never let a line from the old engine setup slip into the new video
                takes.pop(k, None)
            continue
        key = f"voice/{item.project_id}/{item.id}/{k}.auto.wav"
        storage.put(key, wav)
        takes[k] = {"key": key, "ms": int(voice.wav_seconds(wav) * 1000), "line": t, "auto": True, "v": CLONE_VERSION}
        made += 1
    item.design = {**(item.design or {}), "voice_takes": takes}
    session.commit()  # the lines that worked are kept: a retry generates only the rest
    if failed:
        raise clone.CloneError(f"تعذّر توليد {len(failed)} من سطور الفيديو بصوتك: هيتعاد المحاولة، "
                               "أو سجّلها بنفسك من صفحة «صوتي»")
    return made


# ---------------------------------------------------------------- training recordings
_SPLIT = re.compile(r"[.!؟?\n…]+")
_JUNK = re.compile(r"(https?://\S+|#\S+|@\S+|[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F*|«»\"()\[\]])")


def training_sentences(session: Session, project_id) -> list[tuple[str, str]]:
    """(key, sentence) to read: the fixed set first, then sentences taken from this brand's own posts and video
    lines (its words, names and numbers are exactly what the trained voice will have to say), oldest first so
    the list only grows at the end."""
    out = [(f"{TRAIN}{i}", t) for i, t in enumerate(SENTENCES)]
    seen = {t for _, t in out}
    rows = session.execute(select(ContentItem.headline, ContentItem.caption, ContentItem.design).where(
        ContentItem.project_id == project_id).order_by(ContentItem.created_at)).all()
    for headline, caption, design in rows:
        parts = [headline or ""] + _SPLIT.split(caption or "") + list((design or {}).get("video_scenes") or [])
        for raw in parts:
            t = " ".join(_JUNK.sub(" ", raw or "").split()).strip(" ،,:؛-–")
            words = t.split()
            arabic = sum(1 for ch in t if "\u0600" <= ch <= "\u06FF")
            if not 4 <= len(words) <= 18 or arabic < len(t.replace(" ", "")) * 0.6 or t in seen:
                continue
            seen.add(t)
            out.append((f"{TRAIN}x{line_key(t)}", t + "."))
            if len(out) >= len(SENTENCES) + 400:
                return out
    return out


def training_status(session: Session, project_id) -> dict:
    """Which training sentences are recorded, and how much of his voice there is to learn from."""
    done = {n.question_key: n for n in session.scalars(select(VoiceNote).where(
        VoiceNote.project_id == project_id, VoiceNote.question_key.startswith(TRAIN)))}
    takes_ms = sum(r["ms"] for r in references_all(session, project_id))
    rows = [{"index": i, "text": t, "recorded": k in done, "id": str(done[k].id) if k in done else None,
             "own": not k[len(TRAIN):].isdigit()} for i, (k, t) in enumerate(training_sentences(session, project_id))]
    total = sum(n.duration_ms for n in done.values()) + takes_ms
    return {"sentences": rows, "recorded": len(done), "minutes": round(total / 60000, 1),
            "target_minutes": 30, "has_model": bool(model_path(project_id)),
            "new_minutes": _since_model(session, project_id, done.values())}


def _since_model(session: Session, project_id, notes) -> float:
    """Minutes of his voice recorded after the uploaded model was trained (training sentences and video lines he
    read himself): what a new training would learn from. 0 without a model."""
    storage = LocalStorage()
    model = model_path(project_id, storage)
    if not model:
        return 0.0
    since = Path(model).stat().st_mtime
    newer = lambda key: storage._path(key).is_file() and storage._path(key).stat().st_mtime > since  # noqa: E731
    ms = sum(n.duration_ms for n in notes if newer(n.storage_key))
    ms += sum(r["ms"] for r in references_all(session, project_id) if newer(r["key"]))
    return round(ms / 60000, 1)


def references_all(session: Session, project_id) -> list[dict]:
    """All his own line recordings (not training sentences), for the dataset."""
    out = []
    for it in session.scalars(select(ContentItem).where(ContentItem.project_id == project_id,
                                                        ContentItem.media_type == "video")):
        out += [{"key": t["key"], "text": t["line"], "ms": t.get("ms", 0)}
                for t in takes_of(it).values() if not t.get("auto") and not t.get("copy") and t.get("line")]
    return out


def save_training(session: Session, project_id, index: int, data: bytes,
                  storage: LocalStorage | None = None) -> VoiceNote:
    sentences = training_sentences(session, project_id)
    if not 0 <= index < len(sentences):
        raise VoiceError("رقم الجملة غير صحيح")
    storage = storage or LocalStorage()
    wav, secs = to_wav(data, MAX_TAKE_SECONDS)
    key, text = sentences[index]
    note = session.scalar(select(VoiceNote).where(VoiceNote.project_id == project_id, VoiceNote.question_key == key))
    if note is None:
        note = VoiceNote(project_id=project_id, question_key=key, question="تدريب صوتي", storage_key="")
        session.add(note)
        session.flush()
    note.storage_key = f"voice/{project_id}/train/{key[len(TRAIN):]}.wav"
    note.transcript, note.duration_ms = text, int(secs * 1000)
    storage.put(note.storage_key, wav)
    session.commit()
    return note


def dataset_zip(session: Session, project_id, storage: LocalStorage | None = None) -> bytes:
    """Everything he recorded with its exact words, in the layout the training notebook expects:
    wavs/<n>.wav + metadata.csv (file|text). Clips longer than 25 s are left out (training needs short clips)."""
    import io
    import zipfile

    storage = storage or LocalStorage()
    rows = [{"key": n.storage_key, "text": n.transcript, "ms": n.duration_ms} for n in session.scalars(
        select(VoiceNote).where(VoiceNote.project_id == project_id, VoiceNote.question_key.startswith(TRAIN)))]
    rows += references_all(session, project_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        meta = ["file|text"]
        n = 0
        for r in rows:
            p = storage._path(r["key"])
            if not p.is_file() or not r["text"] or r["ms"] > 25000:
                continue
            n += 1
            z.write(p, f"wavs/{n:04d}.wav")
            meta.append(f"wavs/{n:04d}.wav|{r['text'].replace('|', ' ')}")
        z.writestr("metadata.csv", "\n".join(meta) + "\n")
    if n == 0:
        raise VoiceError("لسه مفيش تسجيلات للتدريب")
    return buf.getvalue()


# ---------------------------------------------------------------- redo old videos in his voice
GONE_OUT = ("published", "publishing", "needs_check")  # on the platform (or maybe): a new render cannot replace it
OPEN_PUB = ("scheduled", "awaiting_manual", "failed")
_SKIP_STATUS = ("archived", "rejected")


def _stale_generated(item: ContentItem) -> bool:
    """Lines generated in his voice by an older engine setup (before his pace and the trained model's fill)."""
    return any(t.get("auto") and t.get("v") != CLONE_VERSION for t in takes_of(item).values())


def _not_in_his_voice(session: Session, project_id) -> list[ContentItem]:
    """Video posts whose current video has lines without his voice (made with the automatic voice or silent) or
    with lines generated by an older setup; and upcoming posts that were videos (scenes and lines voiced for
    them) and were turned into images, as he did while the generated voice did not sound like him."""
    from datetime import date

    items = session.scalars(select(ContentItem).where(
        ContentItem.project_id == project_id, ContentItem.status.not_in(_SKIP_STATUS))).all()
    videos = [it for it in items if it.media_type == "video" and it.has_video and not voiceover_of(it)
              and (missing(it) or _stale_generated(it))]
    back = [it for it in items if it.media_type == "image" and (it.design or {}).get("video_scenes") and takes_of(it)
            and it.planned_date and it.planned_date > date.today()]
    return videos + back


def revoice_plan(session: Session, project_id) -> dict:
    from app.models import Publication

    redo, gone = [], []
    for it in _not_in_his_voice(session, project_id):
        statuses = set(session.scalars(select(Publication.status).where(Publication.content_item_id == it.id)))
        (gone if statuses & set(GONE_OUT) else redo).append(it)
    ready, why = clone_ready(session, project_id)
    row = lambda it: {"id": str(it.id), "headline": it.headline, "status": it.status,  # noqa: E731
                      "date": it.planned_date.isoformat() if it.planned_date else None,
                      "back_to_video": it.media_type == "image"}
    return {"ready": ready, "why": why, "mode": voice_mode(session, project_id),
            "redo": [row(it) for it in redo], "published": [row(it) for it in gone]}


def revoice(session: Session, project_id) -> dict:
    """Withdraw every unpublished video post that is not in his voice, cancel its open publications, switch the
    project to his generated voice, and queue a new render; each one comes back to him for approval."""
    from app.content.service import move
    from app.content.state_machine import ContentStatus as S
    from app.designs.factory import get_design_provider
    from app.designs.service import DesignService
    from app.models import Publication

    ready, why = clone_ready(session, project_id)
    if not ready:
        raise VoiceError(why)
    brand = session.scalar(select(BrandProfile).where(BrandProfile.project_id == project_id))
    if brand is None:
        raise VoiceError("املأ هوية العلامة الأول")
    plan = revoice_plan(session, project_id)
    brand.video_voice = "clone"  # every later render (and every new video) uses his generated voice
    session.commit()
    svc = DesignService(session, get_design_provider(session))
    queued, cancelled, failed = 0, 0, []
    for row in plan["redo"]:
        item = session.get(ContentItem, uuid.UUID(row["id"]))
        try:
            for pub in session.scalars(select(Publication).where(Publication.content_item_id == item.id,
                                                                Publication.status.in_(OPEN_PUB))):
                pub.status, pub.last_error = "cancelled", "أُلغي لإعادة إنتاج الفيديو بصوت صاحب العلامة"
                cancelled += 1
            if item.status in ("approved", "pending_approval"):
                move(session, item, S.DRAFT, "withdrawn: video redone in the owner's voice")
            if item.status == "draft":
                move(session, item, S.AI_GENERATED, "video redone in the owner's voice")
            if item.media_type == "image":  # it was a video: a video again, in his voice
                item.media_type = "video"
            item.design = {**(item.design or {}), "resubmit": True}  # back to approval as soon as it is rendered
            svc.enqueue(item.id, force=True)  # commits the withdrawal, the cancellations and the job together
            queued += 1
        except Exception as exc:  # noqa: BLE001 - one bad item must not stop the others
            session.rollback()
            log.exception("revoice failed for %s", row["id"])
            failed.append({"id": row["id"], "error": str(exc)[:200]})
    return {"queued": queued, "cancelled_publications": cancelled, "published_kept": len(plan["published"]),
            "failed": failed}
