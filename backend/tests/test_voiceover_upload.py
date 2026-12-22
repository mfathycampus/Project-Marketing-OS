"""An audio file uploaded for a whole video replaces its voice, and the video is made again with it."""
import uuid

from app import voice_studio as vs
from app.models import ContentItem
from app.video import renderer
from tests.test_voice_studio import recording, video_campaign


def mp3(seconds=3.0) -> bytes:
    import subprocess

    return subprocess.run([renderer.ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i",
                           f"sine=frequency=200:duration={seconds}", "-c:a", "libmp3lame", "-f", "mp3", "-"],
                          capture_output=True, check=True).stdout


def test_uploaded_audio_is_the_voice_of_the_video(client, fake_llm, session, tmp_path, monkeypatch):
    from app.designs.service import DesignService
    from app.storage.local import LocalStorage
    from tests.test_designs import StubProvider

    pid, iid = video_campaign(client, fake_llm, mode="auto")
    remade = []
    monkeypatch.setattr(vs, "remake", lambda s, it: remade.append(it.id))
    r = client.post(f"/api/v1/content-items/{iid}/voiceover", files={"file": ("my-voice.mp3", mp3(), "audio/mpeg")})
    assert r.status_code == 200, r.text
    vo = r.json()["voiceover"]
    assert vo["name"] == "my-voice.mp3" and 2500 < vo["ms"] < 3300 and remade
    assert client.get(f"/api/v1/content-items/{iid}/voiceover").headers["content-type"] == "audio/wav"

    seen = {}

    def fake_render(self, req, on_progress=None):
        seen.update(voice=req.voice, takes=req.takes, voiceover=req.voiceover)
        return renderer.VideoResult(mp4=b"\x00\x00\x00\x18ftypmp42", width=1080, height=1920, duration_ms=1000)

    monkeypatch.setattr(renderer.VideoRenderer, "render", fake_render)
    DesignService(session, StubProvider(), LocalStorage(str(tmp_path))).generate(uuid.UUID(iid))
    assert seen["voice"] == "" and seen["takes"] == [] and seen["voiceover"].endswith(".wav")

    # removing it goes back to the usual voice and makes the video again
    assert client.delete(f"/api/v1/content-items/{iid}/voiceover").status_code == 200
    item = session.get(ContentItem, uuid.UUID(iid))
    session.refresh(item)
    assert not vs.voiceover_of(item) and len(remade) == 2
    assert client.get(f"/api/v1/content-items/{iid}/voiceover").status_code == 404


def test_uploaded_audio_means_no_line_waits_for_me(client, fake_llm, session, monkeypatch):
    pid, iid = video_campaign(client, fake_llm, mode="mine")
    item = session.get(ContentItem, uuid.UUID(iid))
    assert vs.needs_voice(session, item)
    monkeypatch.setattr(vs, "remake", lambda s, it: None)
    client.post(f"/api/v1/content-items/{iid}/voiceover", files={"file": ("a.m4a", recording(2.0), "audio/webm")})
    session.refresh(item)
    assert not vs.needs_voice(session, item)


def test_card_uploaded_audio_satisfies_claude_voice_wait(client, fake_llm, session, monkeypatch):
    """Muse mode + audio uploaded from the post card (no source tag): the wait is over.

    Regression: needs_claude_voice required source="muse", which only the integration
    API sets, so a playable uploaded voice stayed invisible, the banner remained, and
    design generation was refused (surfacing as HTTP 500)."""
    pid, iid = video_campaign(client, fake_llm, mode="muse")
    item = session.get(ContentItem, uuid.UUID(iid))
    assert vs.needs_claude_voice(session, item)
    monkeypatch.setattr(vs, "remake", lambda s, it: None)
    r = client.post(f"/api/v1/content-items/{iid}/voiceover",
                    files={"file": ("maeen-2027-01-01-claude-voice.mp3", mp3(), "audio/mpeg")})
    assert r.status_code == 200, r.text
    session.refresh(item)
    assert "source" not in vs.voiceover_of(item)  # card upload records no source
    assert vs.voiceover_path(item)
    assert not vs.needs_claude_voice(session, item)


def test_an_approved_video_keeps_its_voice(client, fake_llm, session):
    pid, iid = video_campaign(client, fake_llm, mode="auto")
    item = session.get(ContentItem, uuid.UUID(iid))
    item.status = "approved"
    session.commit()
    r = client.post(f"/api/v1/content-items/{iid}/voiceover", files={"file": ("a.mp3", mp3(), "audio/mpeg")})
    assert r.status_code == 409 and "اتعتمد" in r.json()["detail"]


def _wav(tmp_path, seconds):
    wav, secs = vs.to_wav(recording(seconds), 60)
    path = tmp_path / "vo.wav"
    path.write_bytes(wav)
    return str(path), secs


def test_scenes_share_the_uploaded_audio(tmp_path, monkeypatch):
    path, secs = _wav(tmp_path, 4.0)
    monkeypatch.setattr(renderer, "heard_words", lambda p: [])  # no Whisper: by the length of each line
    req = renderer.VideoRequest(scenes=["سطر أول", "سطر تاني أطول بكتير من الأول"], voiceover=path,
                                voice="edge:x", takes=["/nope.wav", ""], music="none")
    durs, clips, words = renderer.VideoRenderer._timeline(req)
    assert len(clips) == 1 and clips[0][0] == renderer.VOICE_LEAD  # one take from the start, nothing else
    assert abs(sum(durs) - (renderer.VOICE_LEAD + secs + 0.45)) < 0.01 and durs[1] > durs[0]
    assert [len(w) for w in words] == [2, 6]


def test_scene_cuts_follow_the_words_heard(tmp_path, monkeypatch):
    path, secs = _wav(tmp_path, 4.0)
    heard = [(0.0, 0.4, "كلمة"), (0.5, 0.9, "تانية"), (2.0, 2.4, "ثالثة"), (2.5, 3.0, "رابعة")]
    monkeypatch.setattr(renderer, "heard_words", lambda p: heard)
    req = renderer.VideoRequest(scenes=["أ ب", "ج د"], voiceover=path, music="none")
    durs, clips, words = renderer.VideoRenderer._timeline(req)
    assert abs(durs[0] - (renderer.VOICE_LEAD + 2.0 - 0.1)) < 0.01  # the second scene starts as "ثالثة" is said
    assert [t for _, _, t in words[1]] == ["ثالثة", "رابعة"]  # captions show what he actually said


def test_claude_mode_blocks_approve_and_schedule_without_voice(client, fake_llm, session, monkeypatch):
    """A Muse-mode video with no voice-over (e.g. rendered edge-tts before the
    project switched) cannot be approved or scheduled, not just not rendered."""
    import pytest

    from app.content import service as content_service
    from app.content.state_machine import InvalidTransition
    from app.publishing.service import PublishingError, schedule
    from datetime import datetime, timedelta, timezone

    pid, iid = video_campaign(client, fake_llm, mode="muse")
    item = session.get(ContentItem, uuid.UUID(iid))
    assert vs.claude_voice_blocker(session, item)
    item.status = "pending_approval"
    session.commit()
    from app.content.state_machine import ContentStatus as S

    with pytest.raises(InvalidTransition, match="بانتظار صوت Muse"):
        content_service.move(session, item, S.APPROVED)
    session.rollback()
    item.status = "approved"
    session.commit()
    with pytest.raises(PublishingError, match="بانتظار صوت Muse"):
        schedule(session, item, datetime.now(timezone.utc) + timedelta(days=1))


def test_claude_voice_alert_closes_and_legacy_render_passes(client, fake_llm, session, monkeypatch):
    """Jan 1 regression: voice attached + rendered before stamping existed.
    The waiting alert must close on read, and the legacy render (voice-over on
    the card, no rendered_voice stamp) must not be blocked; a render stamped
    as automatic TTS must be."""
    from app.insights import alerts
    from app.models import PerformanceAlert

    pid, iid = video_campaign(client, fake_llm, mode="muse")
    item = session.get(ContentItem, uuid.UUID(iid))
    session.add(PerformanceAlert(project_id=item.project_id, fingerprint=f"claude-voice:{item.id}",
                                 severity="info", type="claude_voice_needed",
                                 title="فيديو بانتظار صوت Muse", reason="", action=""))
    session.commit()
    assert alerts.list_alerts(session, item.project_id, unread_only=True)  # still waiting: stays

    monkeypatch.setattr(vs, "remake", lambda s, it: None)
    r = client.post(f"/api/v1/content-items/{iid}/voiceover",
                    files={"file": ("maeen-2027-01-01-claude-voice.mp3", mp3(), "audio/mpeg")})
    assert r.status_code == 200, r.text
    session.refresh(item)
    assert not vs.claude_voice_blocker(session, item)  # legacy render, voice-over on card
    assert alerts.list_alerts(session, item.project_id, unread_only=True) == []  # no false banner

    item.design = {**item.design, "rendered_voice": {"kind": "tts", "voice": "edge:ar-SA-HamedNeural"}}
    session.commit()
    assert "لم تُنتج بصوت Muse" in vs.claude_voice_blocker(session, item)
    item.design = {**item.design, "rendered_voice": {"kind": "voiceover", "key": vs.voiceover_of(item)["key"]}}
    session.commit()
    assert not vs.claude_voice_blocker(session, item)
