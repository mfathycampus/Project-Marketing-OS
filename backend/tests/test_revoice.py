"""Old videos made with the automatic voice (or silent) are redone in the owner's generated voice."""
import uuid

from sqlalchemy import select

from app import voice_studio as vs
from app.designs.service import DesignService
from app.models import ContentItem, DesignJob, Publication
from app.storage.local import LocalStorage
from app.video import clone, renderer
from tests.test_designs import StubProvider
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


def test_old_videos_are_redone_in_my_voice_and_come_back_for_approval(client, fake_llm, session, monkeypatch):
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
    assert r == {"queued": 1, "cancelled_publications": 1, "published_kept": 0, "failed": []}
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert item.status == "design_pending" and vs.voice_mode(session, item.project_id) == "clone"
    assert session.scalar(select(Publication.status).where(Publication.content_item_id == item.id)) == "cancelled"

    job = session.scalar(select(DesignJob).where(DesignJob.content_item_id == item.id, DesignJob.status == "pending"))
    DesignService(session, StubProvider(), LocalStorage()).run_job(job.id)
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert seen[-1]["voice"] == "" and all(seen[-1]["takes"])  # every line in his (generated) voice
    assert item.status == "pending_approval" and "resubmit" not in item.design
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
    come, not published) are made videos again, voiced again by the current engine, and sent back for approval;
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
    assert r["queued"] == 1 and r["cancelled_publications"] == 1
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert item.media_type == "video" and item.status == "design_pending"
    fake_engine.jobs.clear()
    job = session.scalar(select(DesignJob).where(DesignJob.content_item_id == item.id, DesignJob.status == "pending"))
    DesignService(session, StubProvider(), LocalStorage()).run_job(job.id)
    session.expire_all()
    item = session.get(ContentItem, uuid.UUID(iid))
    assert fake_engine.jobs and all(t.get("v") == vs.CLONE_VERSION for t in vs.takes_of(item).values())
    assert item.status == "pending_approval"
    assert client.get(f"/api/v1/projects/{pid}/voice/revoice").json()["redo"] == []
