"""Each project sees only its own media: campaigns, designs, videos, brand logos and the media API."""
import io
import json
import uuid

from PIL import Image

from app.designs.service import DesignService
from app.media.library import assign_existing
from app.models import ContentItem
from app.storage.local import LocalStorage
from tests.test_api import REQ, campaign_payload, make_project
from tests.test_designs import StubProvider


def png(color="white", size=(400, 800)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def two_projects(client):
    a = make_project(client)
    b = client.post("/api/v1/projects", json={"name": "مشروع آخر"}).json()["id"]
    client.put(f"/api/v1/projects/{b}/brand", json={"name": "آخر", "tone": "رسمي", "language": "ar"})
    return a, b


def test_media_api_lists_uploads_and_moves_per_project(client):
    a, b = two_projects(client)
    up = client.post("/api/v1/media", files={"file": ("a.png", png(), "image/png")},
                     data={"description": "شاشة أ", "project_id": a})
    assert up.status_code == 201 and up.json()["project_id"] == a
    client.post("/api/v1/media", files={"file": ("b.png", png("black"), "image/png")}, data={"project_id": b})
    loose = client.post("/api/v1/media", files={"file": ("c.png", png(), "image/png")}).json()
    assert loose["project_id"] is None

    assert [m["description"] for m in client.get(f"/api/v1/media?project_id={a}").json()] == ["شاشة أ"]
    assert len(client.get(f"/api/v1/media?project_id={b}").json()) == 1
    assert [m["id"] for m in client.get("/api/v1/media?unassigned=true").json()] == [loose["id"]]
    assert len(client.get("/api/v1/media").json()) == 3

    moved = client.patch(f"/api/v1/media/{loose['id']}", json={"project_id": b, "move_project": True}).json()
    assert moved["project_id"] == b and client.get("/api/v1/media?unassigned=true").json() == []
    # a description edit alone never moves the item
    assert client.patch(f"/api/v1/media/{loose['id']}", json={"description": "x"}).json()["project_id"] == b
    assert client.post("/api/v1/media", files={"file": ("d.png", png(), "image/png")},
                       data={"project_id": str(uuid.uuid4())}).status_code == 404


def test_campaign_only_sees_its_own_project_media(client, fake_llm, isolated_media_library):
    a, b = two_projects(client)
    mine = isolated_media_library.add("mine.png", png(), "شاشة الطلب في تطبيقنا", project_id=a)
    theirs = isolated_media_library.add("theirs.png", png(), "لوحة مشروع آخر سرية", project_id=b)
    isolated_media_library.add("loose.png", png(), "لقطة بلا مشروع")
    fake_llm.responses.append(campaign_payload(n=1))
    assert client.post(f"/api/v1/projects/{a}/campaigns", json={**REQ, "post_count": 1}).status_code == 201
    sent = fake_llm.calls[0].user_message
    assert mine["id"] in sent and theirs["id"] not in sent and "لقطة بلا مشروع" not in sent

    bad = campaign_payload(n=1)  # the model names another project's image -> rejected and repaired
    bad["content_items"][0]["design"]["fields"]["image_media_id"] = theirs["id"]
    fake_llm.responses += [bad, json.loads(json.dumps(bad))]
    r = client.post(f"/api/v1/projects/{a}/campaigns", json={**REQ, "post_count": 1})
    assert r.status_code == 502 and "unknown image_media_id" in r.json()["detail"]


def test_design_never_uses_another_projects_image_or_logo(client, fake_llm, session, tmp_path, isolated_media_library):
    a, b = two_projects(client)
    theirs = isolated_media_library.add("theirs.png", png("red"), "صورة منتج", project_id=b)
    fake_llm.responses.append(campaign_payload(n=1))
    item = client.post(f"/api/v1/projects/{a}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]
    # even if an id of project B was written into project A's post (old data, manual edit) it is dropped
    row = session.get(ContentItem, uuid.UUID(item["id"]))
    row.design = {**row.design, "fields": {**row.design["fields"], "image_media_id": theirs["id"]}}
    session.commit()
    seen = {}

    class Spy(StubProvider):
        def render(self, req):
            seen["image"], seen["logo"] = req.image_path, req.logo
            return super().render(req)

    DesignService(session, Spy(), LocalStorage(str(tmp_path))).generate(uuid.UUID(item["id"]))
    assert seen == {"image": "", "logo": ""}
    # automatic image choice also stays inside the project, even when the other project's image matches better
    headline = row.headline
    isolated_media_library.update(theirs["id"], description=headline)
    mine = isolated_media_library.add("mine.png", png("blue"), headline + " " + row.caption, project_id=a)
    fake_llm.responses.append(campaign_payload(n=1))
    item2 = client.post(f"/api/v1/projects/{a}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]
    _, req, _ = DesignService(session, Spy(), LocalStorage(str(tmp_path)))._prepare(uuid.UUID(item2["id"]))
    assert req.image_path in ("", isolated_media_library.resolve(mine["id"]))
    assert req.image_path != isolated_media_library.resolve(theirs["id"])


def test_brand_logo_must_come_from_the_same_project(client, isolated_media_library):
    a, b = two_projects(client)
    theirs = isolated_media_library.add("logo.png", png(), "شعار", project_id=b)
    mine = isolated_media_library.add("logo.png", png(), "شعار", project_id=a)
    brand = client.get(f"/api/v1/projects/{a}/brand-brain").json()["brand"]
    assert client.put(f"/api/v1/projects/{a}/brand", json={**brand, "logo_media_id": theirs["id"]}).status_code == 422
    assert client.put(f"/api/v1/projects/{a}/brand", json={**brand, "logo_media_id": mine["id"]}).status_code == 200


def test_existing_media_is_assigned_only_where_the_owner_is_certain(client, fake_llm, session, isolated_media_library):
    lib = isolated_media_library
    a, b = two_projects(client)

    def legacy(name):  # saved before projects were separated: no project_id key at all
        m = lib.add(name + ".png", png(), name)
        m.pop("project_id")
        lib._save(m)
        return m

    logo_a, used_by_b, shared, unused = legacy("logo"), legacy("post"), legacy("shared"), legacy("unused")
    brand = client.get(f"/api/v1/projects/{a}/brand-brain").json()["brand"]
    from app.models import BrandProfile, Project

    session.get(Project, uuid.UUID(a)).brand_profile.logo_media_id = logo_a["id"]
    session.commit()  # before the API calls below: in tests every session shares one connection
    for pid, mids in ((b, [used_by_b["id"], shared["id"]]), (a, [shared["id"]])):
        fake_llm.responses.append(campaign_payload(n=1))
        item = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]
        row = session.get(ContentItem, uuid.UUID(item["id"]))
        row.design = {**row.design, "video_media": mids}
    session.commit()

    assert assign_existing(session, lib) == {"assigned": 2, "unassigned": 2}
    owner = {m["id"]: m["project_id"] for m in lib.list()}
    assert owner[logo_a["id"]] == a and owner[used_by_b["id"]] == b
    assert owner[shared["id"]] is None  # used by two projects: the user decides
    assert owner[unused["id"]] is None  # two projects exist, no evidence: never guessed
    assert assign_existing(session, lib) == {"assigned": 0, "unassigned": 0}  # idempotent
    assert brand is not None and BrandProfile is not None


def test_single_project_gets_all_legacy_media(client, session, isolated_media_library):
    pid = make_project(client)
    m = isolated_media_library.add("x.png", png(), "x")
    m.pop("project_id")
    isolated_media_library._save(m)
    assert assign_existing(session, isolated_media_library) == {"assigned": 1, "unassigned": 0}
    assert isolated_media_library.get(m["id"])["project_id"] == pid


def test_studio_script_uses_the_chosen_projects_media(client, fake_llm, isolated_media_library):
    a, b = two_projects(client)
    mine = isolated_media_library.add("m.png", png(), "شاشة أ", project_id=a)
    isolated_media_library.add("t.png", png(), "شاشة ب السرية", project_id=b)
    fake_llm.responses.append({"title": "t", "brand_name": "b", "scenes": ["أ", "ب"], "broll": ["", ""],
                               "media": [mine["id"], ""], "stats": [], "compare": [], "hooks": [], "cta": "c"})
    r = client.post("/api/v1/studio/script", json={"prompt": "فيديو قصير", "project_id": a})
    assert r.status_code == 200 and r.json()["media"][0] == mine["id"]
    sent = fake_llm.calls[0].user_message
    assert "شاشة أ" in sent and "شاشة ب السرية" not in sent


def test_bulk_delete_only_confirmed_project_and_archives_marked_calendar(client, session, isolated_media_library):
    a, b = two_projects(client)
    for name in ("01-sajjalni-v6.png", "old.png"):
        isolated_media_library.add(name, png(), name, project_id=a)
    keep = isolated_media_library.add("keep.png", png("black"), "keep", project_id=b)
    from app.models import Campaign, ContentItem
    camp = Campaign(project_id=uuid.UUID(a), name="manual", objective="x")
    session.add(camp); session.flush()
    item = ContentItem(project_id=uuid.UUID(a), campaign_id=camp.id, platform="instagram",
                       headline="01-sajjalni-v6", status="pending_approval")
    other = ContentItem(project_id=uuid.UUID(b), campaign_id=camp.id, platform="instagram",
                        headline="01-sajjalni-v6", status="approved")
    session.add_all([item, other]); session.commit()
    body = {"project_id": a, "expected_media_count": 2, "confirm": "DELETE_PROJECT_MEDIA",
            "archive_content_name_contains": "-v6", "expected_calendar_count": 1}
    assert client.post("/api/v1/media/bulk-delete", json={**body, "expected_media_count": 3}).status_code == 409
    assert len(client.get(f"/api/v1/media?project_id={a}").json()) == 2
    r = client.post("/api/v1/media/bulk-delete", json=body)
    assert r.status_code == 200 and r.json() == {"deleted_media": 2, "archived_calendar": 1, "cancelled_publications": 0}
    assert client.get(f"/api/v1/media?project_id={a}").json() == []
    assert [m["id"] for m in client.get(f"/api/v1/media?project_id={b}").json()] == [keep["id"]]
    session.refresh(item); session.refresh(other)
    assert item.status == "archived" and other.status == "approved"


def test_bulk_delete_force_archives_all_project_content(client, session, isolated_media_library):
    a, b = two_projects(client)
    isolated_media_library.add("old.png", png(), "old", project_id=a)
    keep = isolated_media_library.add("keep.png", png("black"), "keep", project_id=b)
    from app.models import Campaign, ContentItem
    camp = Campaign(project_id=uuid.UUID(a), name="manual", objective="x")
    session.add(camp); session.flush()
    items = [ContentItem(project_id=uuid.UUID(a), campaign_id=camp.id, platform="instagram",
                         headline=h, status="approved") for h in ("2026-12-09 carousel", "other")]
    session.add_all(items); session.commit()
    body = {"project_id": a, "expected_media_count": 1, "confirm": "DELETE_PROJECT_MEDIA",
            "force_archive_all": True, "expected_calendar_count": 2}
    assert client.post("/api/v1/media/bulk-delete", json={**body, "expected_calendar_count": 1}).status_code == 409
    r = client.post("/api/v1/media/bulk-delete", json=body)
    assert r.status_code == 200 and r.json()["archived_calendar"] == 2
    assert client.get(f"/api/v1/media?project_id={a}").json() == []
    assert [m["id"] for m in client.get(f"/api/v1/media?project_id={b}").json()] == [keep["id"]]
