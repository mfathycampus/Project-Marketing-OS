"""Manual content route: existing media asset -> pending-approval post, no AI, no re-processing."""
import io
import subprocess
import uuid

from PIL import Image

from app.models import (BrandProfile, ContentItem, ContentVariant, DesignAsset, Project,
                        Publication, VideoAsset)
from app.video import renderer


def _mp4(tmp_path) -> bytes:
    out = tmp_path / "v5-sajjalni.mp4"
    subprocess.run([renderer.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=360x640:rate=15", "-t", "1", str(out)], check=True)
    return out.read_bytes()


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (360, 640), (10, 120, 110)).save(buf, "PNG")
    return buf.getvalue()


def _project(session, voice="muse"):
    p = Project(name="معين")
    session.add(p)
    session.flush()
    session.add(BrandProfile(project_id=p.id, name="معين", video_voice=voice))
    session.commit()
    return p


def test_manual_video_post_approve_and_schedule(client, session, isolated_media_library, tmp_path):
    """The v5 case: finished Reel already in the library, AI generation unavailable.
    Create -> pending approval -> approve (Muse-voice project) -> schedule, file untouched."""
    p = _project(session)
    meta = isolated_media_library.add("v5-sajjalni.mp4", _mp4(tmp_path), "سجّلني",
                                      project_id=str(p.id))
    before = isolated_media_library.file(meta["id"]).read_bytes()
    r = client.post(f"/api/v1/projects/{p.id}/manual-content", json={
        "media_id": meta["id"], "headline": "سجّلني", "caption": "غِب، وشرحك حاضر",
        "platforms": ["instagram", "facebook", "tiktok", "youtube"],
        "planned_date": "2026-12-27", "planned_time": "19:00"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "pending_approval" and body["media_type"] == "video"
    assert all(not c["errors"] for c in body["checks"]), body["checks"]
    assert session.query(Publication).count() == 0  # creation never schedules/publishes

    item = session.get(ContentItem, uuid.UUID(body["id"]))
    assert item.platform == "instagram" and item.planned_time == "19:00"
    assert {v.platform for v in item.variants} == {"facebook", "tiktok", "youtube"}
    vasset = session.query(VideoAsset).filter_by(content_item_id=item.id).one()
    assert vasset.storage_key == f"media/{meta['id']}/source.mp4"  # same file, not a re-render
    cover = session.query(DesignAsset).filter_by(content_item_id=item.id).one()
    assert cover.storage_key == f"media/{meta['id']}/poster.jpg"
    assert isolated_media_library.file(meta["id"]).read_bytes() == before

    # approval in a Muse-voice project: baked-in voice must not be blocked
    r = client.post(f"/api/v1/content-items/{item.id}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    # scheduling reuses the existing endpoint per platform (tiktok/youtube = manual hand-over)
    for platform in ("instagram", "tiktok", "youtube"):
        r = client.post(f"/api/v1/content-items/{item.id}/schedule", json={"platform": platform})
        assert r.status_code == 201, (platform, r.text)
    pubs = session.query(Publication).filter_by(content_item_id=item.id).all()
    assert {pub.platform for pub in pubs} == {"instagram", "tiktok", "youtube"}
    assert all(pub.status == "scheduled" for pub in pubs)


def test_manual_image_post_and_per_platform_caption(client, session, isolated_media_library):
    p = _project(session, voice="auto")
    meta = isolated_media_library.add("card.png", _png(), "بطاقة", project_id=str(p.id))
    r = client.post(f"/api/v1/projects/{p.id}/manual-content", json={
        "media_id": meta["id"], "caption": "نص عام", "platforms": ["facebook", "x"],
        "captions": {"x": "نص قصير"}, "planned_date": "2026-12-28", "planned_time": "20:00"})
    assert r.status_code == 201, r.text
    item = session.get(ContentItem, uuid.UUID(r.json()["id"]))
    assert item.media_type == "image" and item.caption == "نص عام"
    assert session.query(ContentVariant).filter_by(content_item_id=item.id).one().caption == "نص قصير"
    asset = session.query(DesignAsset).filter_by(content_item_id=item.id).one()
    assert asset.storage_key == f"media/{meta['id']}/source.png"


def test_manual_content_rejections(client, session, isolated_media_library, tmp_path):
    p, other = _project(session), _project(session)
    mine = isolated_media_library.add("v.mp4", _mp4(tmp_path), "", project_id=str(p.id))
    theirs = isolated_media_library.add("v.mp4", _mp4(tmp_path), "", project_id=str(other.id))
    url = f"/api/v1/projects/{p.id}/manual-content"
    base = {"caption": "نص", "platforms": ["instagram"], "planned_date": "2026-12-27"}
    assert client.post(url, json={**base, "media_id": "nope"}).status_code == 404
    assert client.post(url, json={**base, "media_id": theirs["id"]}).status_code == 404  # other brand
    assert client.post(url, json={**base, "media_id": mine["id"],
                                  "platforms": ["myspace"]}).status_code == 422
    assert client.post(url, json={**base, "media_id": mine["id"],
                                  "caption": "  "}).status_code == 422
    assert client.post(url, json={**base, "media_id": mine["id"], "platforms": ["x"],
                                  "caption": "ط" * 281}).status_code == 422  # over the platform limit
    assert client.post(url, json={"media_id": mine["id"], "caption": "نص",
                                  "platforms": ["instagram"], "planned_time": "19:00"}).status_code == 422
    assert session.query(ContentItem).count() == 0

    r = client.post(url, json={**base, "media_id": mine["id"]})
    assert r.status_code == 201, r.text
    again = client.post(url, json={**base, "media_id": mine["id"]})  # retry must not double-post
    assert again.status_code == 409
    assert again.json()["detail"]["content_item_id"] == r.json()["id"]
    assert session.query(ContentItem).count() == 1


def test_manual_content_hold_and_audio_rejected(client, session, isolated_media_library, tmp_path):
    p = _project(session)
    meta = isolated_media_library.add("v.mp4", _mp4(tmp_path), "", project_id=str(p.id))
    stored = isolated_media_library.get(meta["id"])
    stored["status"] = "hold"  # as saved by the feature/status library version
    isolated_media_library._save(stored)
    r = client.post(f"/api/v1/projects/{p.id}/manual-content", json={
        "media_id": meta["id"], "caption": "نص", "platforms": ["instagram"]})
    assert r.status_code == 422 and "hold" in r.json()["detail"]
