"""A sentence he recorded once is his voice in every post that says it; new posts do not repeat the old ones
(story, sentences, pictures); and the bounds and failure paths from the 18 Nov review."""
import copy
import uuid

import pytest

from app import voice_studio as vs
from app.models import ContentItem
from tests.test_api import REQ, campaign_payload, make_project
from tests.test_voice_studio import fake_engine, recording


def set_voice(client, pid, mode):
    brand = client.get(f"/api/v1/projects/{pid}/brand-brain").json()["brand"]
    client.put(f"/api/v1/projects/{pid}/brand", json={**brand, "video_voice": mode})


def add_video(client, fake_llm, pid, scenes, headline="عنوان جديد"):
    data = campaign_payload(n=1)
    it = data["content_items"][0]
    it["media_type"], it["headline"] = "video", headline
    it["design"] = {**it["design"], "video_scenes": scenes}
    fake_llm.responses.append(data)
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1, "video_count": 1})
    assert r.status_code == 201, r.text
    return r.json()["items"][0]["id"]


def record_all(client, iid, n):
    for i in range(n):
        r = client.post(f"/api/v1/content-items/{iid}/voice-takes/{i}",
                        files={"file": ("rec.webm", recording(1.0 + i * 0.2), "audio/webm")})
        assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- his recordings are reused

def test_a_sentence_i_recorded_is_my_voice_in_the_next_post(client, fake_llm, session, monkeypatch):
    pid = make_project(client)
    set_voice(client, pid, "mine")
    designed = []
    monkeypatch.setattr(vs, "design_when_ready", lambda s, it: designed.append(str(it.id)) or True)
    a = add_video(client, fake_llm, pid, ["سطر أول قصير", "سطر تاني أطول شوية"], headline="الأول")
    record_all(client, a, 3)  # 2 scenes + the call to action
    # a new post says the first line again (other punctuation, an emphasis mark) and ends with the same cta
    b = add_video(client, fake_llm, pid, ["سطر *أول* قصير!", "جملة جديدة خالص"], headline="التاني")
    page = client.get(f"/api/v1/projects/{pid}/voice").json()
    row = next(q for q in page["queue"] if q["id"] == b)
    assert row["remaining"] == 1 and [ln["reused"] for ln in row["lines"]] == [True, False, True]
    assert client.get(f"/api/v1/content-items/{b}/voice-takes/0").status_code == 200  # his recording plays
    # the copy belongs to the new post: removing it from the first post never silences this one
    item_b = session.get(ContentItem, uuid.UUID(b))
    session.refresh(item_b)
    assert all(t["key"].startswith(f"voice/{pid}/{b}/") for t in vs.takes_of(item_b).values())
    # copies are not new training data and not a second reference
    assert len(vs.references_all(session, uuid.UUID(pid))) == 3
    # recording the last new line designs it
    r = client.post(f"/api/v1/content-items/{b}/voice-takes/1", files={"file": ("r.webm", recording(1.1), "audio/webm")})
    assert r.json()["remaining"] == 0 and b in designed


def test_recording_a_line_fills_my_other_waiting_posts(client, fake_llm, session, monkeypatch):
    pid = make_project(client)
    set_voice(client, pid, "mine")
    designed = []
    monkeypatch.setattr(vs, "design_when_ready", lambda s, it: designed.append(str(it.id)) or True)
    a = add_video(client, fake_llm, pid, ["نفس الجملة بالظبط"], headline="أ")
    b = add_video(client, fake_llm, pid, ["نفس الجملة بالظبط"], headline="ب")
    out = record_all(client, a, 2)
    assert b in out["shared_with"] and b in out["also_designing"]  # b had nothing else to record


def test_a_training_sentence_from_my_post_voices_that_post(client, fake_llm, session):
    pid = make_project(client)
    set_voice(client, pid, "mine")
    iid = add_video(client, fake_llm, pid, ["سطر تاني أطول شوية من الأول"])
    sentences = client.get(f"/api/v1/projects/{pid}/voice/training").json()["sentences"]
    own = next(s for s in sentences if s["text"].startswith("سطر تاني أطول"))
    client.post(f"/api/v1/projects/{pid}/voice/training/{own['index']}",
                files={"file": ("a.webm", recording(2), "audio/webm")})
    item = session.get(ContentItem, uuid.UUID(iid))
    assert vs.adopt_recorded(session, item) == 1 and len(vs.missing(item)) == 1  # only the cta is left


def test_generated_voice_is_used_only_for_lines_i_never_recorded(client, fake_llm, session, monkeypatch):
    from app.video import clone

    pid = make_project(client)
    set_voice(client, pid, "mine")
    a = add_video(client, fake_llm, pid, ["جملة سجلتها بصوتي فعلا"], headline="أ")
    record_all(client, a, 2)
    for i in range(3):  # references for the generated voice
        client.post(f"/api/v1/projects/{pid}/voice/training/{i}", files={"file": ("a.webm", recording(5), "audio/webm")})
    set_voice(client, pid, "clone")
    b = add_video(client, fake_llm, pid, ["جملة سجلتها بصوتي فعلا", "وجملة ما اتسجلتش قبل كده"], headline="ب")
    fake_engine.jobs.clear()
    monkeypatch.setattr(clone, "_run", fake_engine)
    item = session.get(ContentItem, uuid.UUID(b))
    assert vs.fill_clone_takes(session, item) == 1
    assert [ln["text"] for ln in fake_engine.jobs[0]["lines"]] == ["وجملة ما اتسجلتش قبل كده"]
    takes = vs.takes_of(item)
    assert not takes[vs.line_key("جملة سجلتها بصوتي فعلا")].get("auto")


def test_an_old_generated_line_that_fails_again_never_reaches_the_video(client, fake_llm, session, monkeypatch):
    from app.video import clone

    pid = make_project(client)
    set_voice(client, pid, "clone")
    for i in range(3):
        client.post(f"/api/v1/projects/{pid}/voice/training/{i}", files={"file": ("a.webm", recording(5), "audio/webm")})
    iid = add_video(client, fake_llm, pid, ["سطر من الإعداد القديم"])
    monkeypatch.setattr(clone, "_run", fake_engine)
    item = session.get(ContentItem, uuid.UUID(iid))
    vs.fill_clone_takes(session, item)
    takes = copy.deepcopy(item.design["voice_takes"])
    first = vs.line_key("سطر من الإعداد القديم")
    takes[first]["v"] = 1  # made by an older engine setup
    item.design = {**item.design, "voice_takes": takes}
    session.commit()
    monkeypatch.setattr(clone, "_run", lambda job, timeout: None)  # the engine writes nothing this time
    with pytest.raises(clone.CloneError):
        vs.fill_clone_takes(session, item)
    session.refresh(item)
    assert first not in vs.takes_of(item) and vs.take_paths(item)[0] == ""


# ---------------------------------------------------------------- new posts are new

def test_pictures_already_shown_lose_to_fresh_relevant_ones():
    from app.designs.assets import choose_best_image

    imgs = [{"id": "a", "kind": "image", "description": "لوحة الحملات", "width": 1080, "height": 1080, "created_at": 2},
            {"id": "b", "kind": "image", "description": "لوحة الحملات اليومية", "width": 1080, "height": 1080, "created_at": 1},
            {"id": "c", "kind": "image", "description": "قطة", "width": 1080, "height": 1080, "created_at": 3}]
    assert choose_best_image(imgs, "لوحة الحملات", "offer_square")["id"] == "a"
    assert choose_best_image(imgs, "لوحة الحملات", "offer_square", usage={"a": 2})["id"] == "b"
    assert choose_best_image(imgs, "شيء آخر", "offer_square") is None  # no signal: no picture, as before


def test_video_screens_already_shown_lose_ties():
    from app.designs.service import fill_scene_media

    lib = [{"id": "x", "kind": "video", "description": "شاشة"}, {"id": "y", "kind": "video", "description": "شاشة"}]
    assert fill_scene_media(["مشهد"], [""], lib, "", [], [])[0] == "x"
    assert fill_scene_media(["مشهد"], [""], lib, "", [], [], usage={"x": 3})[0] == "y"


def test_every_post_gets_its_own_story_format(client, fake_llm, session):
    from app.content.variety import STORY_FORMATS, pick_formats

    pid = make_project(client)
    picked = pick_formats(session, uuid.UUID(pid), 5, seed="s")
    assert len(set(picked)) == 5 and all(p in dict(STORY_FORMATS) for p in picked)
    fake_llm.responses.append(campaign_payload(n=1))
    client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    assert "<item_formats>" in fake_llm.calls[-1].user_message
    used = session.query(ContentItem).filter(ContentItem.project_id == uuid.UUID(pid)).one().design["story_format"]
    assert used not in pick_formats(session, uuid.UUID(pid), 5, seed="s")  # the next campaign tells it otherwise


def test_a_repetitive_campaign_is_rewritten_once(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    repeat = campaign_payload(n=2)  # both items reuse the last post's headline
    fresh = campaign_payload(n=2)
    fresh["content_items"][0]["headline"], fresh["content_items"][1]["headline"] = "فكرة أولى جديدة", "فكرة تانية مختلفة"
    fake_llm.responses += [repeat, fresh]
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    assert r.status_code == 201
    assert [i["headline"] for i in r.json()["items"]] == ["فكرة أولى جديدة", "فكرة تانية مختلفة"]
    assert "too repetitive" in fake_llm.calls[-1].history[-1]["content"]


def test_a_failed_rewrite_keeps_the_first_campaign(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=2))  # repetitive; the rewrite then returns nothing usable
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    assert r.status_code == 201 and len(r.json()["items"]) == 2


# ---------------------------------------------------------------- bounds and failure paths

def test_long_idempotency_keys_are_refused_not_cut(client):
    pid = make_project(client)
    url = f"/api/v1/projects/{pid}/campaigns"
    r = client.post(url, json=REQ, headers={"x-async": "true", "idempotency-key": "k" * 121})
    assert r.status_code == 400
    assert client.post(url, json=REQ, headers={"x-async": "true", "idempotency-key": "k" * 120}).status_code == 202


def test_each_design_field_has_a_length(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    assert client.patch(f"/api/v1/content-items/{iid}", json={"fields": {"description": "x" * 5000}}).status_code == 422
    assert client.patch(f"/api/v1/content-items/{iid}", json={"video_scenes": ["x" * 5000]}).status_code == 422
    assert client.patch(f"/api/v1/content-items/{iid}", json={"fields": {"description": "قصير"}}).status_code == 200


def test_login_attempts_are_reserved_before_the_check(session):
    from app import security

    allowed = [security.login_attempt(session, "1.2.3.4|admin") for _ in range(8)]
    assert allowed == [True] * security.MAX_FAILURES + [False] * 3
    security.login_ok(session, "1.2.3.4|admin")
    assert security.login_attempt(session, "1.2.3.4|admin")


def test_a_failed_second_try_keeps_the_good_first_line(tmp_path):
    from tests.test_voice_studio import _worker

    w = _worker()
    out = str(tmp_path / "l.wav")
    calls = iter(["first"])

    def infer(text, path, speed):
        value = next(calls, None)
        if value is None:
            raise RuntimeError("inference failed")
        open(path, "w").write("1.0")

    tries = w.speak(infer, "سطر", out, 1.0, 2.0, lambda p: float(open(p).read()))
    assert tries[0]["kept"] and "error" in tries[1] and open(out).read() == "1.0"
    assert not (tmp_path / "l.wav.second.wav").exists()
