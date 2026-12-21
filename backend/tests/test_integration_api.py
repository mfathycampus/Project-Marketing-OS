import hashlib
import subprocess
import uuid

from app.config import settings
from app.models import ContentItem, Project, Publication, VideoAsset
from app.video import renderer

KEY = "test-key-not-a-secret"


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "integration_api_key_hash",
                        hashlib.sha256(KEY.encode()).hexdigest())


def _mp3(seconds=1.0) -> bytes:
    return subprocess.run([renderer.ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i",
                           f"sine=frequency=200:duration={seconds}", "-c:a", "libmp3lame",
                           "-f", "mp3", "-"], capture_output=True, check=True).stdout


def _mp4(tmp_path) -> bytes:
    out = tmp_path / "reel.mp4"
    subprocess.run([renderer.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=360x640:rate=15", "-t", "1", str(out)], check=True)
    return out.read_bytes()


def test_integration_disabled_without_hash(client, monkeypatch):
    monkeypatch.setattr(settings, "integration_api_key_hash", "")
    assert client.get("/api/v1/integration/projects").status_code == 503


def test_integration_requires_key(client, monkeypatch):
    _enable(monkeypatch)
    assert client.get("/api/v1/integration/projects").status_code == 401
    assert client.get("/api/v1/integration/projects",
                      headers={"X-API-Key": "wrong"}).status_code == 401


def test_calendar_and_draft(client, session, monkeypatch):
    _enable(monkeypatch)
    p = Project(name="Maeen")
    session.add(p); session.commit()
    h = {"X-API-Key": KEY}
    r = client.get("/api/v1/integration/projects", headers=h)
    assert r.status_code == 200 and r.json()[0]["name"] == "Maeen"
    r = client.post(f"/api/v1/integration/projects/{p.id}/drafts", headers=h,
                    json={"platform": "instagram", "headline": "Hook",
                          "caption": "Caption", "planned_date": "2026-12-24"})
    assert r.status_code == 201 and r.json()["status"] == "pending_approval"
    r = client.get(f"/api/v1/integration/projects/{p.id}/calendar", headers=h)
    assert r.status_code == 200
    assert r.json()["items"][0]["headline"] == "Hook"
    assert r.json()["publications"] == []  # draft creation never publishes/schedules


def test_media_draft_audio_voiceover(client, session, monkeypatch):
    _enable(monkeypatch)
    p = Project(name="Maeen")
    session.add(p); session.commit()
    url = f"/api/v1/integration/projects/{p.id}/media-drafts"
    # no key, no upload
    assert client.post(url, files={"file": ("v.mp3", _mp3(), "audio/mpeg")},
                       data={"platform": "instagram"}).status_code == 401
    r = client.post(url, headers={"X-API-Key": KEY},
                    files={"file": ("voice.mp3", _mp3(), "audio/mpeg")},
                    data={"platform": "instagram", "headline": "Hook", "caption": "Caption",
                          "planned_date": "2026-12-24", "planned_time": "08:00"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "pending_approval" and body["kind"] == "audio"
    assert "getmaeen.com" in body["pinned_comment"]
    item = session.get(ContentItem, uuid.UUID(body["id"]))
    assert item.media_type == "video" and item.status == "pending_approval"
    assert item.design["voiceover"]["media_id"] == body["media_id"]
    assert item.design["pinned_comment"] == body["pinned_comment"]
    assert session.query(Publication).count() == 0  # never schedules/publishes


def test_media_draft_video_ready_asset(client, session, monkeypatch, tmp_path):
    _enable(monkeypatch)
    p = Project(name="Maeen")
    session.add(p); session.commit()
    r = client.post(f"/api/v1/integration/projects/{p.id}/media-drafts",
                    headers={"X-API-Key": KEY},
                    files={"file": ("reel.mp4", _mp4(tmp_path), "video/mp4")},
                    data={"platform": "tiktok", "headline": "Reel"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "video" and body["status"] == "pending_approval"
    asset = session.query(VideoAsset).filter_by(content_item_id=uuid.UUID(body["id"])).one()
    assert asset.storage_key == f"media/{body['media_id']}/source.mp4"
    assert (asset.width, asset.height) == (360, 640)
    assert session.query(Publication).count() == 0


def test_media_draft_rejects_bad_type_and_oversize(client, session, monkeypatch):
    _enable(monkeypatch)
    p = Project(name="Maeen")
    session.add(p); session.commit()
    url = f"/api/v1/integration/projects/{p.id}/media-drafts"
    h = {"X-API-Key": KEY}
    r = client.post(url, headers=h, files={"file": ("x.exe", b"MZ", "application/octet-stream")},
                    data={"platform": "instagram"})
    assert r.status_code == 422
    r = client.post(url, headers=h, files={"file": ("fake.mp3", b"not audio", "audio/mpeg")},
                    data={"platform": "instagram"})
    assert r.status_code == 422  # content is probed, extension alone is not trusted
    big = b"\0" * (25 * 1024 * 1024 + 1)
    r = client.post(url, headers=h, files={"file": ("big.mp3", big, "audio/mpeg")},
                    data={"platform": "instagram"})
    assert r.status_code == 413
    assert session.query(ContentItem).count() == 0


def test_claude_voice_jobs_and_attach(client, session, monkeypatch):
    """Muse mode: a waiting video is listed with its script, Muse attaches its voice,
    the video re-renders back to pending_approval, and nothing is published."""
    from app.models import BrandProfile, Campaign

    _enable(monkeypatch)
    p = Project(name="معين")
    session.add(p); session.flush()
    session.add(BrandProfile(project_id=p.id, name="معين", video_voice="muse"))
    c = Campaign(project_id=p.id, name="auto", objective="x", source="autopilot")
    session.add(c); session.flush()
    item = ContentItem(project_id=p.id, campaign_id=c.id, platform="instagram",
                       headline="عنوان", caption="كابشن", cta="جرّبه", media_type="video",
                       status="pending_approval",
                       design={"video_scenes": ["المشهد الأول", "المشهد الثاني"]})
    session.add(item); session.commit()
    h = {"X-API-Key": KEY}
    r = client.get(f"/api/v1/integration/projects/{p.id}/voice-jobs", headers=h)
    assert r.status_code == 200, r.text
    jobs = r.json()["jobs"]
    assert len(jobs) == 1 and jobs[0]["id"] == str(item.id)
    assert "المشهد الأول" in jobs[0]["script"]
    # attach Muse's voice: re-render is queued, back to approval, never published
    r = client.post(f"/api/v1/integration/projects/{p.id}/content-items/{item.id}/voiceover",
                    headers=h, files={"file": ("claude.mp3", _mp3(2), "audio/mpeg")})
    assert r.status_code == 200, r.text
    session.refresh(item)
    assert item.design["voiceover"]["source"] == "muse"
    assert session.query(Publication).count() == 0
    # no longer waiting
    r = client.get(f"/api/v1/integration/projects/{p.id}/voice-jobs", headers=h)
    assert r.json()["jobs"] == []
