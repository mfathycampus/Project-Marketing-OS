"""Voice studio: video posts wait for the owner's recordings, are designed with them, and spoken answers feed
campaign generation."""
import copy
import subprocess
import uuid

from app.config import settings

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


def _worker():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("silma_worker", Path(vs.__file__).parents[1] / "voice_engine" / "silma_worker.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    return w


def _silma_seconds(gen, ref_text, ref_seconds, speed):
    """How long SILMA makes a line (silma_tts 1.0.5, infer_process), in seconds."""
    import re

    ref_text = ref_text + (" " if len(ref_text[-1].encode("utf-8")) == 1 else "")
    marks = len(re.findall(r"[ً-ْ]", gen))
    speed = speed * (1.3 if marks and marks / len(gen) > 0.2 else 1)
    if len(gen) < 25:
        speed = max(speed / 1.3, 0.3)
    return ref_seconds / len(ref_text) * len(gen) / speed


def test_generated_lines_follow_my_own_pace():
    """The real case: his 7 s reference, a fully diacritised line. Left to SILMA, a line was given about twice the
    time he takes to say it (checked by running silma_tts 1.0.5's own infer_process with a stand-in model), so it
    came out slow and flat, unlike him; with speed_for it lasts letters / his pace."""
    w = _worker()
    ref_text = "كل فريق عنده تسجيلات اجتماعات وشروحات أنظمة محفوظة وما أحد يرجع لها. "  # as SILMA leaves it
    ref_seconds = 7.85  # 7.05 s of his speech, edges trimmed, + the second of silence SILMA appends
    rate = 11.7  # letters per second in his recordings
    gen = "دَلِيلٌ وَاحِدٌ سِتُّ سَاعَاتٍ؟ كَانَ هَذَا وَاقِعَنَا"
    target = sum(ch.isalpha() for ch in gen) / rate
    assert _silma_seconds(gen, ref_text, ref_seconds, 1.0) > target * 1.3  # the bug
    speed = w.speed_for(gen, ref_text, ref_seconds, rate)
    assert abs(_silma_seconds(gen, ref_text, ref_seconds, speed) - target) < 0.05
    short = "جَرِّبْ الْآنَ"  # under 25 characters: SILMA slows it down by another 1.3
    assert abs(_silma_seconds(short, ref_text, ref_seconds, w.speed_for(short, ref_text, ref_seconds, rate))
               - sum(ch.isalpha() for ch in short) / rate) < 0.05
    # nothing measured yet, or nothing to say: SILMA's own estimate, never a wild speed
    assert w.speed_for(gen, ref_text, ref_seconds, None) == 1.0 and w.speed_for("...", ref_text, ref_seconds, rate) == 1.0
    assert 0.7 <= w.speed_for(gen, ref_text, 60.0, rate) <= 3.0


def test_my_pace_is_measured_from_my_recordings(client, fake_llm, session):
    pid = make_project(client)
    assert vs.speaking_rate(session, uuid.UUID(pid)) is None  # nothing recorded yet
    sentences = client.get(f"/api/v1/projects/{pid}/voice/training").json()["sentences"]
    picks = [s for s in sentences if not any(ch.isdigit() for ch in s["text"])][:3]
    for s in picks:
        r = client.post(f"/api/v1/projects/{pid}/voice/training/{s['index']}",
                        files={"file": ("a.webm", recording(4), "audio/webm")})
        assert r.status_code == 200
    notes = {n.transcript: n.duration_ms for n in session.query(VoiceNote).all()}
    expected = sorted(sum(ch.isalpha() for ch in t) / (ms / 1000) for t, ms in notes.items())[1]
    assert vs.speaking_rate(session, uuid.UUID(pid)) == round(min(18.0, max(6.0, expected)), 2)


def test_a_reference_longer_than_silma_takes_is_not_used(client, fake_llm, session):
    """SILMA cuts references over 8 s and swaps our exact words for its own transcription of the cut."""
    pid = make_project(client)
    client.post(f"/api/v1/projects/{pid}/voice/training/0", files={"file": ("a.webm", recording(10), "audio/webm")})
    assert vs.references(session, uuid.UUID(pid)) == []
    client.post(f"/api/v1/projects/{pid}/voice/training/1", files={"file": ("a.webm", recording(6), "audio/webm")})
    assert [r["text"] for r in vs.references(session, uuid.UUID(pid))] == [vs.SENTENCES[1]]


def test_lines_generated_by_the_old_setup_are_generated_again(client, fake_llm, session, monkeypatch):
    from app.video import clone

    pid, iid = video_campaign(client, fake_llm, mode="clone")
    for i in range(3):  # enough of his voice to measure his pace
        client.post(f"/api/v1/projects/{pid}/voice/training/{i}", files={"file": ("a.webm", recording(5), "audio/webm")})
    fake_engine.jobs.clear()
    monkeypatch.setattr(clone, "_run", fake_engine)
    item = session.get(ContentItem, uuid.UUID(iid))
    assert vs.fill_clone_takes(session, item) == len(vs.lines_for(item))
    job = fake_engine.jobs[0]
    assert job["steps"] == 32 and job["rate"] == vs.speaking_rate(session, uuid.UUID(pid))
    assert vs.fill_clone_takes(session, item) == 0  # up to date: nothing generated again
    takes = copy.deepcopy(item.design["voice_takes"])
    first = vs.line_key(vs.lines_for(item)[0])
    takes[first].pop("v")  # made before this fix
    item.design = {**item.design, "voice_takes": takes}
    session.commit()
    assert vs.fill_clone_takes(session, item) == 1
    assert [ln["text"] for ln in fake_engine.jobs[-1]["lines"]] == [vs.lines_for(item)[0]]


def test_training_notebook_is_built_from_its_source():
    """The app serves tools/train_my_voice.ipynb; tools/train_my_voice.py is what gets edited and reviewed."""
    import importlib.util
    import json
    from pathlib import Path

    tools = Path(vs.__file__).resolve().parents[2] / "tools"
    spec = importlib.util.spec_from_file_location("build_notebook", tools / "build_notebook.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    built = b.notebook((tools / "train_my_voice.py").read_text(encoding="utf-8"))
    served = json.loads((tools / "train_my_voice.ipynb").read_text(encoding="utf-8"))
    assert served["cells"] == built["cells"], "run: python tools/build_notebook.py"


def test_training_notebook_really_trains():
    """Three things that made the first notebook produce SILMA unchanged (found by running it end to end):
    SILMA's model.pt is a full training state, so F5's trainer resumed it (every epoch skipped, learning rate ~0,
    EMA frozen at step 646330); F5 1.1.7 drops the last <100 rows of the dataset; and its data script takes a
    folder, not a csv."""
    from pathlib import Path

    src = (Path(vs.__file__).resolve().parents[2] / "tools" / "train_my_voice.py").read_text(encoding="utf-8")
    assert '"--pretrain", f"{WORK}/model_init.pt"' in src and "--pretrain {SILMA}" not in src
    assert "shell=True" not in src and "extractall" not in src and "safe_extract(data_zip, ds)" in src
    assert 'torch.save({"ema_model_state_dict": ema}, dst)' in src and 'ema["step"] = torch.zeros_like' in src
    assert "writer.finalize()" in src and "prepare_csv_wavs.py {DS} {OUT}" not in src


def test_a_generated_line_far_from_my_length_is_generated_again(tmp_path):
    """His trained model spoke a 1.6 s line in 0.8 s: the length is measured and the line made once more with the
    speed scaled by what came out; the closer of the two is kept."""
    w = _worker()
    out = str(tmp_path / "l.wav")
    made = []

    def model(fills):  # a stand-in that answers speed like his model (length ~ speed ** -1.5): 2 s * fills at 1
        def infer(text, path, speed):
            made.append(speed)
            open(path, "w").write(str(round(2.0 * fills * speed ** -1.5, 3)))
        return infer

    seconds = lambda p: float(open(p).read())  # noqa: E731
    assert w.speak(model(1.0), "سطر", out, 1.0, 2.1, seconds) == [{"speed": 1.0, "audio": 2.0}]  # close enough
    made.clear()
    tries = w.speak(model(0.5), "سطر", out, 1.0, 2.0, seconds)  # comes out at half its length
    assert made == [1.0, 0.63] and tries[1]["kept"] and abs(seconds(out) - 2.0) < 0.02

    calls = iter([1.6, 9.0])  # the second try is worse: the first one stays
    def erratic(text, path, speed):
        open(path, "w").write(str(next(calls)))
    tries = w.speak(erratic, "سطر", out, 1.0, 2.0, seconds)
    assert tries[0].get("kept") and seconds(out) == 1.6
    assert w.speak(model(0.5), "سطر", out, 1.0, None, seconds) == [{"speed": 1.0, "audio": 1.0}]  # no pace known yet


def test_spoken_seconds_ignores_the_silence_around_the_line(tmp_path):
    import numpy as np
    sf = pytest.importorskip("soundfile")

    sr = 24000
    x = np.zeros(sr * 3, dtype=np.int16)
    x[sr // 2: sr // 2 + int(1.5 * sr)] = (8000 * np.sin(np.arange(int(1.5 * sr)) / 7)).astype(np.int16)
    sf.write(tmp_path / "l.wav", x, sr, subtype="PCM_16")
    assert abs(_worker().spoken_seconds(str(tmp_path / "l.wav")) - 1.5) < 0.02


def test_how_much_the_model_fills_is_learned_per_model(tmp_path, monkeypatch):
    """What the engine measured on each line is kept (last 10, per uploaded model) and its median given back, so
    the next lines start at the right speed instead of needing a second try."""
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    pid = uuid.uuid4()
    assert vs.clone_fill(pid) is None
    vs.learn_fill(pid, [{"ok": True, "fill_seen": 0.5}, {"ok": True, "fill_seen": 0.6}, {"ok": False},
                        {"ok": True, "fill_seen": 40}, {"ok": True, "fill_seen": 0.4}])
    assert vs.clone_fill(pid) == 0.5
    vs.learn_fill(pid, [{"ok": True, "fill_seen": 0.55}] * 12)
    assert len(vs.clone_settings(pid)["fill"]["seen"]) == 10 and vs.clone_fill(pid) == 0.55
    model = tmp_path / "voice" / str(pid) / "model_mine.pt"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"x" * 100)  # newly trained weights: their own record
    assert vs.clone_fill(pid) is None


def test_the_engine_reports_how_much_it_filled():
    w = _worker()
    # what his trained model really did with "مع معين تسجّل مرة وحدة بس" (target 1.8 s): 0.43 of it at the base
    # speed, then 1.53 of it at 0.43 x base. Both tries point at the same speed factor, ~0.57
    tries = [{"speed": 1.8, "audio": 0.774}, {"speed": 0.774, "audio": 2.754, "kept": True}]
    assert abs(w.fill_seen(tries, 1.8, 1.8) - 0.57) < 0.01
    assert all(abs(w.fill_seen([t], 1.8, 1.8) - 0.57) < 0.01 for t in tries)
    assert w.fill_seen(tries, None, 1.8) is None


def test_my_voice_sample_runs_in_the_background(client, fake_llm, session, tmp_path, monkeypatch):
    """The sample takes minutes on the server: the click returns at once, the page asks for the result, and a
    second click while it runs gets the same one instead of starting another."""
    import time
    from app.video import clone

    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(clone, "available", lambda: True)
    pid = make_project(client)
    client.post(f"/api/v1/projects/{pid}/voice/training/0", files={"file": ("a.webm", recording(5), "audio/webm")})
    started = []
    gate = __import__("threading").Event()

    def engine(job, timeout):
        started.append(job)
        gate.wait(5)
        fake_engine(job, timeout)
        return [{"out": job["lines"][0]["out"], "ok": True, "fill_seen": 0.5}]

    monkeypatch.setattr(clone, "_run", engine)
    first = client.post(f"/api/v1/projects/{pid}/voice/try", json={"text": "جملة تجربة"}).json()
    assert first["status"] == "running"
    again = client.post(f"/api/v1/projects/{pid}/voice/try", json={"text": "جملة تانية"}).json()
    assert again["id"] == first["id"]
    gate.set()
    for _ in range(100):
        st = client.get(f"/api/v1/projects/{pid}/voice/try/{first['id']}").json()
        if st["status"] != "running":
            break
        time.sleep(0.1)
    assert st["status"] == "done", st
    audio = client.get(f"/api/v1/projects/{pid}/voice/try/{first['id']}/audio")
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"
    assert len(started) == 1 and vs.clone_fill(uuid.UUID(pid)) == 0.5  # learned from the sample
    assert client.get(f"/api/v1/projects/{pid}/voice/try/{'0' * 32}").status_code == 404


def test_voice_generations_wait_for_each_other(tmp_path, monkeypatch):
    from app.video import clone

    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with clone._OneAtATime():
        with pytest.raises(clone.CloneError):
            with clone._OneAtATime(wait=0.3):
                pass
    with clone._OneAtATime(wait=0.3):  # free again
        pass
