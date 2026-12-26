"""Old videos made with the automatic voice (or silent) are redone in the owner's generated voice."""
import uuid

from sqlalchemy import select

from app import voice_studio as vs
from app.designs.service import DesignService
from app.models import ContentItem, DesignJob, Publication
from app.storage.local import LocalStorage
from app.video import clone, renderer
from tests.test_designs import StubProvider
from tests.test_api import make_project
from tests.test_voice_studio import fake_engine, recording, video_campaign


def _fake_render(monkeypatch, seen):
    def render(self, req, on_progress=None):
        seen.append({"voice": req.voice, "takes": list(req.takes)})
        return renderer.VideoResult(mp4=b"\x00\x00\x00\x18ftypmp42", width=1080, height=1920, duration_ms=1000)
    monkeypatch.setattr(renderer.VideoRenderer, "render", render)


def _approved_auto_video(client, fake_llm, session, monkeypatch, seen):
    pid, iid = video_campaign(client, fake_llm, mode="auto")
    _fake_render(monkeypatch, seen)
    DesignService(session, StubProvider(), LocalStorage()).generate(uuid.UUID(iid))
    assert client.post(f"/api/v1/content-items/{iid}/submit").status_code == 200
    assert client.post(f"/api/v1/content-items/{iid}/approve", params={"force": True}).status_code == 200
    assert client.post(f"/api/v1/content-items/{iid}/schedule",
                       json={"scheduled_at": "2030-01-01T10:00:00+00:00"}).status_code == 201
    return pid, iid


def test_old_videos_are_redone_in_my_voice_keeping_approval_and_schedule(client, fake_llm, session, monkeypatch):
    seen = []
    pid, iid = _approved_auto_video(client, fake_llm, session, monkeypatch, seen)
    assert not any(seen[-1]["takes"])  # made without his voice (automatic voice, or silent)

    # not ready yet: no engine / no reference recording -> nothing is touched
    monkeypatch.setattr(clone, "available", lambda: False)
    plan = client.get(f"/api/v1/projects/{pid}/voice/revoice").json()
    assert [r["id"] for r in plan["redo"]] == [iid] and not plan["ready"]
    assert client.post(f"/api/v1/projects/{pid}/voice/revoice").status_code == 409
    assert session.get(ContentItem, uuid.UUID(iid)).status == "approved"

    monkeypatch.setattr(clone, "available", lambda: True)
    monkeypatch.setattr(clone, "_run", fake_engine)
    client.post(f"/api/v1/projects/{pid}/voice/training/3", files={"file": ("a.webm", recording(5), "audio/webm")})
    r = client.post(f"/api/v1/projects/{pid}/voice/revoice").json()
    assert r == {"queued": 1, "cancelled_publications": 0, "published_kept": 0, "failed": []}
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    # file swap only (2026-12-26): approval and schedule stay exactly as they were
    assert item.status == "approved" and vs.voice_mode(session, item.project_id) == "clone"
    assert session.scalar(select(Publication.status).where(Publication.content_item_id == item.id)) == "scheduled"

    job = session.scalar(select(DesignJob).where(DesignJob.content_item_id == item.id, DesignJob.status == "pending"))
    DesignService(session, StubProvider(), LocalStorage()).run_job(job.id)
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert seen[-1]["voice"] == "" and all(seen[-1]["takes"])  # every line in his (generated) voice
    assert item.status == "approved" and "resubmit" not in item.design and "preserve_status" not in item.design
    assert session.scalar(select(Publication.status).where(Publication.content_item_id == item.id)) == "scheduled"
    assert client.get(f"/api/v1/projects/{pid}/voice/revoice").json()["redo"] == []


def test_published_videos_are_listed_but_never_touched(client, fake_llm, session, monkeypatch):
    pid, iid = _approved_auto_video(client, fake_llm, session, monkeypatch, [])
    pub = session.scalar(select(Publication).where(Publication.content_item_id == uuid.UUID(iid)))
    pub.status = "published"
    session.commit()
    monkeypatch.setattr(clone, "available", lambda: True)
    client.post(f"/api/v1/projects/{pid}/voice/training/3", files={"file": ("a.webm", recording(5), "audio/webm")})
    plan = client.get(f"/api/v1/projects/{pid}/voice/revoice").json()
    assert plan["redo"] == [] and [r["id"] for r in plan["published"]] == [iid]
    r = client.post(f"/api/v1/projects/{pid}/voice/revoice").json()
    assert r["queued"] == 0 and r["published_kept"] == 1
    session.expire_all()
    assert session.get(ContentItem, uuid.UUID(iid)).status == "approved"
    assert session.get(Publication, pub.id).status == "published"


def test_videos_turned_into_images_come_back_as_videos_in_my_voice(client, fake_llm, session, monkeypatch):
    """While the generated voice did not sound like him he turned the coming videos into images. Those (still to
    come, not published) are made videos again, voiced again by the current engine, keeping approval and schedule;
    a post made as an image from the start is left alone."""
    from datetime import date, timedelta

    seen = []
    monkeypatch.setattr(clone, "available", lambda: True)
    monkeypatch.setattr(clone, "_run", fake_engine)
    pid, iid = video_campaign(client, fake_llm, mode="clone")
    client.post(f"/api/v1/projects/{pid}/voice/training/3", files={"file": ("a.webm", recording(5), "audio/webm")})
    _fake_render(monkeypatch, seen)
    DesignService(session, StubProvider(), LocalStorage()).generate(uuid.UUID(iid))
    item = session.get(ContentItem, uuid.UUID(iid))
    old = {k: {kk: vv for kk, vv in t.items() if kk != "v"} for k, t in vs.takes_of(item).items()}  # older engine
    item.design = {**item.design, "voice_takes": old}
    item.planned_date = date.today() + timedelta(days=9)
    session.commit()
    assert client.post(f"/api/v1/content-items/{iid}/submit").status_code == 200
    assert client.patch(f"/api/v1/content-items/{iid}", json={"media_type": "image"}).status_code in (200, 409)
    item = session.get(ContentItem, uuid.UUID(iid))
    item.media_type = "image"  # what he did
    session.commit()
    assert client.post(f"/api/v1/content-items/{iid}/approve", params={"force": True}).status_code == 200
    assert client.post(f"/api/v1/content-items/{iid}/schedule",
                       json={"scheduled_at": "2030-01-01T10:00:00+00:00"}).status_code == 201

    plan = client.get(f"/api/v1/projects/{pid}/voice/revoice").json()
    assert [(r["id"], r["back_to_video"]) for r in plan["redo"]] == [(iid, True)]
    r = client.post(f"/api/v1/projects/{pid}/voice/revoice").json()
    assert r["queued"] == 1 and r["cancelled_publications"] == 0
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert item.media_type == "video" and item.status == "approved"
    fake_engine.jobs.clear()
    job = session.scalar(select(DesignJob).where(DesignJob.content_item_id == item.id, DesignJob.status == "pending"))
    DesignService(session, StubProvider(), LocalStorage()).run_job(job.id)
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert fake_engine.jobs and all(t.get("v") == vs.CLONE_VERSION for t in vs.takes_of(item).values())
    assert item.status == "approved"
    assert client.get(f"/api/v1/projects/{pid}/voice/revoice").json()["redo"] == []


def test_a_line_i_record_replaces_the_generated_one_in_a_video_waiting_for_approval(client, fake_llm, session,
                                                                                    monkeypatch):
    """A word the generated voice does not say clearly: he records that line himself on the video waiting for his
    approval (no need to reject it), then has the video made again; it comes back for approval with his line."""
    seen = []
    monkeypatch.setattr(clone, "available", lambda: True)
    monkeypatch.setattr(clone, "_run", fake_engine)
    pid, iid = video_campaign(client, fake_llm, mode="clone")
    client.post(f"/api/v1/projects/{pid}/voice/training/3", files={"file": ("a.webm", recording(5), "audio/webm")})
    _fake_render(monkeypatch, seen)
    DesignService(session, StubProvider(), LocalStorage()).generate(uuid.UUID(iid))
    assert client.post(f"/api/v1/content-items/{iid}/submit").status_code == 200
    item = session.get(ContentItem, uuid.UUID(iid))
    assert item.status == "pending_approval" and all(t.get("auto") for t in vs.takes_of(item).values())

    r = client.post(f"/api/v1/content-items/{iid}/voice-takes/1", files={"file": ("a.webm", recording(3), "audio/webm")})
    assert r.status_code == 200 and r.json()["voice_changed"]
    q = client.get(f"/api/v1/projects/{pid}/voice").json()["queue"]
    row = next(x for x in q if x["id"] == iid)
    assert row["voice_changed"] and not row["lines"][1]["auto"] and row["lines"][0]["auto"]

    fake_engine.jobs.clear()
    assert client.post(f"/api/v1/content-items/{iid}/voice/rerender").status_code == 200
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert item.status == "design_pending"
    job = session.scalar(select(DesignJob).where(DesignJob.content_item_id == item.id, DesignJob.status == "pending"))
    DesignService(session, StubProvider(), LocalStorage()).run_job(job.id)
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert item.status == "pending_approval" and "voice_changed" not in item.design
    assert not fake_engine.jobs  # the other generated lines are kept as they were: nothing generated again
    assert all(seen[-1]["takes"])

    # once approved, a line is recorded again only after rejecting it
    assert client.post(f"/api/v1/content-items/{iid}/approve", params={"force": True}).status_code == 200
    assert client.post(f"/api/v1/content-items/{iid}/voice-takes/0",
                       files={"file": ("a.webm", recording(3), "audio/webm")}).status_code == 409
    assert client.post(f"/api/v1/content-items/{iid}/voice/rerender").status_code == 409


def test_the_training_page_counts_what_i_recorded_since_the_model(client, fake_llm, session):
    import os
    import time

    pid = make_project(client)
    client.post(f"/api/v1/projects/{pid}/voice/training/0", files={"file": ("a.webm", recording(5), "audio/webm")})
    assert client.get(f"/api/v1/projects/{pid}/voice/training").json()["new_minutes"] == 0  # no model yet
    model = LocalStorage()._path(f"voice/{pid}/model_mine.pt")
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"x")
    os.utime(model, (time.time() - 60, time.time() - 60))  # trained before the next recordings
    for i in (1, 2):
        client.post(f"/api/v1/projects/{pid}/voice/training/{i}", files={"file": ("a.webm", recording(30), "audio/webm")})
    t = client.get(f"/api/v1/projects/{pid}/voice/training").json()
    assert t["has_model"] and 0.9 <= t["new_minutes"] <= 1.1  # the two new recordings, not the one before


def test_revoice_plan_survives_a_video_post_without_cta(client, fake_llm, session, monkeypatch):
    """Regression 2026-12-26: an old/manual video post with no cta made GET /voice/revoice explode
    with DesignSpecError: missing required field cta, because the voice lines were read through the
    design template's validation. The lines come from the post's fields directly now."""
    seen = []
    pid, iid = _approved_auto_video(client, fake_llm, session, monkeypatch, seen)
    item = session.get(ContentItem, uuid.UUID(iid))
    fields = {k: v for k, v in ((item.design or {}).get("fields") or {}).items() if k.lower() != "cta"}
    item.cta = ""
    item.design = {**(item.design or {}), "fields": fields}
    session.commit()
    assert vs.lines_for(item)  # scene lines still readable without a cta
    r = client.get(f"/api/v1/projects/{pid}/voice/revoice")
    assert r.status_code == 200
    assert [x["id"] for x in r.json()["redo"]] == [iid]


def test_failed_swap_restores_image_and_due_publication_waits_for_new_file(client, fake_llm, session, monkeypatch):
    """Review 2026-12-26: a failed image->video swap must leave an image, and a
    publication that comes due mid-render must wait instead of publishing the old voice."""
    from datetime import datetime, timezone

    from app.publishing import service as pub_service

    seen = []
    pid, iid = _approved_auto_video(client, fake_llm, session, monkeypatch, seen)
    item = session.get(ContentItem, uuid.UUID(iid))
    from datetime import date, timedelta
    item.media_type = "image"
    item.planned_date = date.today() + timedelta(days=9)
    item.design = {**item.design, "video_scenes": item.design.get("video_scenes") or ["مشهد"],
                   "voice_takes": {"0": {"key": "x", "auto": True}}}
    pub = session.scalar(select(Publication).where(Publication.content_item_id == item.id))
    pub.scheduled_at = datetime(2020, 1, 1, tzinfo=timezone.utc)  # already due
    session.commit()
    monkeypatch.setattr(clone, "available", lambda: True)
    monkeypatch.setattr(clone, "_run", fake_engine)
    client.post(f"/api/v1/projects/{pid}/voice/training/3", files={"file": ("a.webm", recording(5), "audio/webm")})
    assert client.post(f"/api/v1/projects/{pid}/voice/revoice").json()["queued"] == 1
    session.expire_all()
    assert pub_service.claim_due(session) is None  # waits for the swap, old file never goes out
    assert session.get(Publication, pub.id).status == "scheduled"

    def boom(self, req, on_progress=None):
        raise RuntimeError("render exploded")
    monkeypatch.setattr(renderer.VideoRenderer, "render", boom)
    job = session.scalar(select(DesignJob).where(DesignJob.content_item_id == item.id, DesignJob.status == "pending"))
    try:
        DesignService(session, StubProvider(), LocalStorage()).run_job(job.id)
    except RuntimeError:
        pass
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert item.media_type == "image" and item.status == "approved"
    assert "preserve_status" not in item.design and "preserve_media_type" not in item.design
    assert session.get(Publication, pub.id).status == "scheduled"
