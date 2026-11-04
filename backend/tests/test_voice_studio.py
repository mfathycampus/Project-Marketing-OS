"""Voice studio: video posts wait for the owner's recordings, are designed with them, and spoken answers feed
campaign generation."""
import copy
import subprocess
import uuid

import pytest

from app import voice_studio as vs
from app.models import ContentItem, VoiceNote
from app.video import renderer
from tests.test_api import GOOD_ITEM, REQ, campaign_payload, make_project


def recording(seconds=1.5, freq=220) -> bytes:
    """A short 'voice' (a tone) as a browser would send it (webm/opus)."""
    return subprocess.run([renderer.ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i",
                           f"sine=frequency={freq}:duration={seconds}", "-c:a", "libopus", "-f", "webm", "-"],
                          capture_output=True, check=True).stdout


def video_campaign(client, fake_llm, mode="mine"):
    pid = make_project(client)
    brand = client.get(f"/api/v1/projects/{pid}/brand-brain").json()["brand"]
    client.put(f"/api/v1/projects/{pid}/brand", json={**brand, "video_voice": mode})
    data = campaign_payload(n=1)
    it = data["content_items"][0]
    it["media_type"] = "video"
    it["design"] = {**it["design"], "video_scenes": ["سطر أول قصير", "سطر تاني أطول شوية"]}
    fake_llm.responses.append(data)
    camp = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1, "video_count": 1}).json()
    return pid, camp["items"][0]["id"]


def test_recordings_are_cleaned_and_bounded():
    wav, secs = vs.to_wav(recording(1.5), 30)
    assert wav[:4] == b"RIFF" and 1.2 < secs < 1.7
    with pytest.raises(vs.VoiceError):
        vs.to_wav(b"x" * 100, 30)
    with pytest.raises(vs.VoiceError, match="أطول"):
        vs.to_wav(recording(4), 2)


def test_video_waits_for_my_voice_then_designs_itself(client, fake_llm, session, monkeypatch):
    pid, iid = video_campaign(client, fake_llm)
    queued = []
    monkeypatch.setattr(vs, "design_when_ready", lambda s, it: queued.append(it.id) or True)
    page = client.get(f"/api/v1/projects/{pid}/voice").json()
    assert page["mode"] == "mine" and page["queue"][0]["remaining"] == 3  # 2 scenes + the call to action
    lines = [ln["text"] for ln in page["queue"][0]["lines"]]
    assert lines[0] == "سطر أول قصير" and lines[-1] == GOOD_ITEM["cta"]
    # the design button explains instead of rendering a silent video
    r = client.post(f"/api/v1/content-items/{iid}/design")
    assert r.status_code == 409 and "صوتي" in r.json()["detail"]
    for i in range(3):
        r = client.post(f"/api/v1/content-items/{iid}/voice-takes/{i}",
                        files={"file": ("rec.webm", recording(1.0 + i * 0.3), "audio/webm")}).json()
    assert r["remaining"] == 0 and r["designing"] is True and queued
    assert client.get(f"/api/v1/content-items/{iid}/voice-takes/1").headers["content-type"] == "audio/wav"
    item = session.get(ContentItem, uuid.UUID(iid))
    session.refresh(item)
    assert all(vs.take_paths(item)) and not vs.needs_voice(session, item)
    # editing a line asks for that line again
    client.patch(f"/api/v1/content-items/{iid}", json={"cta": "احجز الآن"})
    session.refresh(item)
    assert vs.missing(item) == [2]


def test_my_recordings_are_the_voice_over(client, fake_llm, session, tmp_path, monkeypatch):
    from app.designs.service import DesignService
    from app.storage.local import LocalStorage
    from tests.test_designs import StubProvider

    pid, iid = video_campaign(client, fake_llm)
    monkeypatch.setattr(vs, "design_when_ready", lambda s, it: True)
    for i in range(3):
        client.post(f"/api/v1/content-items/{iid}/voice-takes/{i}", files={"file": ("r.webm", recording(), "audio/webm")})
    seen = {}

    def fake_render(self, req, on_progress=None):
        seen.update(voice=req.voice, takes=req.takes)
        return renderer.VideoResult(mp4=b"\x00\x00\x00\x18ftypmp42", width=1080, height=1920, duration_ms=1000)

    monkeypatch.setattr(renderer.VideoRenderer, "render", fake_render)
    DesignService(session, StubProvider(), LocalStorage(str(tmp_path))).generate(uuid.UUID(iid))
    assert seen["voice"] == "" and len(seen["takes"]) == 3 and all(seen["takes"])


def test_scene_lasts_as_long_as_i_speak(tmp_path):
    wav, secs = vs.to_wav(recording(2.0), 30)
    take = tmp_path / "t.wav"
    take.write_bytes(wav)
    req = renderer.VideoRequest(scenes=["أ ب ج", "د"], takes=[str(take), ""], music="none")
    durs, clips, words = renderer.VideoRenderer._timeline(req)
    assert durs[0] >= secs + 0.3 and len(clips) == 1 and words[1] is None and len(words[0]) == 3


def test_spoken_answers_feed_the_campaigns(client, fake_llm, session, monkeypatch):
    pid = make_project(client)
    monkeypatch.setattr(vs, "transcribe_quietly", lambda path: "")
    qs = client.get(f"/api/v1/projects/{pid}/voice").json()["questions"]
    first = qs[0]["key"]
    n = client.post(f"/api/v1/projects/{pid}/voice/notes", data={"question_key": first},
                    files={"file": ("a.webm", recording(2), "audio/webm")}).json()
    assert n["question"] and n["transcript"] == ""
    client.patch(f"/api/v1/projects/{pid}/voice/notes/{n['id']}",
                 json={"transcript": "عميلة كانت بتكتب الدليل في يومين، دلوقتي في ساعة"})
    page = client.get(f"/api/v1/projects/{pid}/voice").json()
    assert page["questions"][0]["key"] != first  # an answered question moves back
    fake_llm.responses.append(campaign_payload())
    client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    assert "<owner_voice_notes>" in fake_llm.calls[-1].user_message
    assert "دلوقتي في ساعة" in fake_llm.calls[-1].user_message
    assert client.get(f"/api/v1/projects/{pid}/voice/notes/{n['id']}/audio").headers["content-type"] == "audio/wav"
    assert client.delete(f"/api/v1/projects/{pid}/voice/notes/{n['id']}").status_code == 204
    assert session.query(VoiceNote).count() == 0


def test_autopilot_does_not_design_a_video_waiting_for_my_voice(client, fake_llm, session):
    from app.autopilot import service as ap
    from app.models import PerformanceAlert, Project

    pid, iid = video_campaign(client, fake_llm)
    item = session.get(ContentItem, uuid.UUID(iid))
    from app.models import Campaign
    session.get(Campaign, item.campaign_id).source = "autopilot"
    session.commit()
    queued, _ = ap._advance(session, session.get(Project, uuid.UUID(pid)))
    assert queued == 0
    assert session.query(PerformanceAlert).filter(PerformanceAlert.fingerprint == f"voice:{iid}").count() == 1


# ---------- generated voice ("clone") and training ----------

def fake_engine(job, timeout):
    """Stands in for the SILMA worker: writes a short tone for every line, like the real one writes speech."""
    for i, ln in enumerate(job["lines"]):
        subprocess.run([renderer.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={300 + 40 * i}:duration=1.2", ln["out"]], check=True)
    fake_engine.jobs.append(job)


fake_engine.jobs = []


def test_training_sentences_feed_the_dataset_and_the_reference(client, fake_llm, session):
    import io
    import zipfile

    pid = make_project(client)
    t = client.get(f"/api/v1/projects/{pid}/voice/training").json()
    assert len(t["sentences"]) >= 100 and t["minutes"] == 0
    r = client.post(f"/api/v1/projects/{pid}/voice/training/0", files={"file": ("a.webm", recording(5), "audio/webm")})
    assert r.status_code == 200
    t = client.get(f"/api/v1/projects/{pid}/voice/training").json()
    assert t["recorded"] == 1 and t["sentences"][0]["recorded"] and t["minutes"] > 0
    refs = vs.references(session, uuid.UUID(pid))
    assert refs and refs[0]["text"] == t["sentences"][0]["text"]
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/v1/projects/{pid}/voice/dataset.zip").content))
    meta = z.read("metadata.csv").decode().splitlines()
    assert meta[0] == "file|text" and meta[1].startswith("wavs/0001.wav|") and "wavs/0001.wav" in z.namelist()
    # training recordings are not "answers": they never reach the campaign prompt
    assert vs.notes_text(session, uuid.UUID(pid)) == ""
    assert client.get(f"/api/v1/projects/{pid}/voice").json()["notes"] == []


def test_clone_mode_speaks_unrecorded_lines_in_my_voice(client, fake_llm, session, tmp_path, monkeypatch):
    from app.designs.service import DesignService
    from app.storage.local import LocalStorage
    from app.video import clone
    from tests.test_designs import StubProvider

    pid, iid = video_campaign(client, fake_llm, mode="clone")
    client.post(f"/api/v1/projects/{pid}/voice/training/3", files={"file": ("a.webm", recording(5), "audio/webm")})
    item = session.get(ContentItem, uuid.UUID(iid))
    assert not vs.needs_voice(session, item)  # nothing waits for him in this mode
    # one line he recorded himself: kept, never generated
    client.post(f"/api/v1/content-items/{iid}/voice-takes/0", files={"file": ("r.webm", recording(), "audio/webm")})
    fake_engine.jobs.clear()
    monkeypatch.setattr(clone, "_run", fake_engine)
    client.put(f"/api/v1/projects/{pid}/voice/clone-settings", json={"pronunciations": {"جرب": "جَرِّبْ"}})
    seen = {}

    def fake_render(self, req, on_progress=None):
        seen.update(takes=req.takes, voice=req.voice)
        return renderer.VideoResult(mp4=b"\x00\x00\x00\x18ftypmp42", width=1080, height=1920, duration_ms=1000)

    monkeypatch.setattr(renderer.VideoRenderer, "render", fake_render)
    session.refresh(item)
    DesignService(session, StubProvider(), LocalStorage()).generate(uuid.UUID(iid))
    job = fake_engine.jobs[0]
    assert [ln["text"] for ln in job["lines"]] == vs.lines_for(item)[1:]  # only the two lines he did not record
    assert job["pronunciations"] == {"جرب": "جَرِّبْ"} and job["ref_text"] == vs.SENTENCES[3]
    assert seen["voice"] == "" and len(seen["takes"]) == 3 and all(seen["takes"])
    session.refresh(item)
    rows = client.get(f"/api/v1/projects/{pid}/voice").json()["queue"][0]["lines"]
    assert [r["auto"] for r in rows] == [False, True, True]
    # a re-render does not generate again
    DesignService(session, StubProvider(), LocalStorage()).generate(uuid.UUID(iid))
    assert len(fake_engine.jobs) == 1


def test_try_my_voice_and_model_upload_are_explained(client, fake_llm, monkeypatch):
    from app.video import clone

    pid = make_project(client)
    monkeypatch.setattr(clone, "available", lambda: False)
    r = client.post(f"/api/v1/projects/{pid}/voice/try", json={"text": "جملة تجربة"})
    assert r.status_code == 409 and "مثبت" in r.json()["detail"]
    bad = client.post(f"/api/v1/projects/{pid}/voice/model", files={"file": ("model_mine.pt", b"not a model", "application/octet-stream")})
    assert bad.status_code == 422
    assert client.get("/api/v1/voice/notebook").headers["content-disposition"].endswith('train_my_voice.ipynb"')


def test_worker_text_preparation_keeps_fixed_pronunciations():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("silma_worker", Path(vs.__file__).parents[1] / "voice_engine" / "silma_worker.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    out = w.prepare("جرّب معين الآن.", {"جرب": "جَرِّبْ", "معين": "مُعِينْ"}, lambda s: "جَرَبٌ مُعِينٌ الْآنَ.")
    assert out == "جَرِّبْ مُعِينْ الْآنَ."


def test_worker_spells_numbers_without_nemo():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("silma_worker", Path(vs.__file__).parents[1] / "voice_engine" / "silma_worker.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    assert w.spell_numbers("الاشتراك بـ 70 ريال") == "الاشتراك بـ سبعين ريال"
    assert w.spell_numbers("خصم 20%") == "خصم عشرين بالمية"
    assert w.spell_numbers("٣ خطوات و1250 ساعة") == "ثلاثة خطوات وألف وميتين وخمسين ساعة"


def test_more_training_sentences_come_from_my_posts(client, fake_llm, session):
    pid = make_project(client)
    data = campaign_payload(n=1)
    data["content_items"][0]["caption"] = "سجّل شاشتك مرة وحدة ومعين يكتب لك الدليل كامل. #معين https://x.y قصير."
    fake_llm.responses.append(data)
    client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    t = client.get(f"/api/v1/projects/{pid}/voice/training").json()
    own = [s for s in t["sentences"] if s["own"]]
    assert [s["text"] for s in own] == ["سجّل شاشتك مرة وحدة ومعين يكتب لك الدليل كامل."]  # hashtag, link, short bits out
    r = client.post(f"/api/v1/projects/{pid}/voice/training/{own[0]['index']}",
                    files={"file": ("a.webm", recording(3), "audio/webm")})
    assert r.status_code == 200
    t = client.get(f"/api/v1/projects/{pid}/voice/training").json()
    assert next(s for s in t["sentences"] if s["own"])["recorded"]
    assert client.get(f"/api/v1/projects/{pid}/voice/training/{own[0]['index']}/audio").status_code == 200
