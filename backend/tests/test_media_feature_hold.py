"""Media feature + status(active/hold): listing per feature, and hold is never picked automatically.

Backward compatibility is part of the contract: an item saved before these fields existed (no
`feature`/`status` keys in meta.json) reads back as feature=""/status="active" and keeps being
offered and picked exactly as before.
"""
import pytest

from app.designs.assets import choose_best_image
from app.designs.service import fill_scene_media
from app.media.library import MediaError, describe_for_ai, is_active
from tests.test_api import REQ, campaign_payload, make_project
from tests.test_media_projects import png


def item(mid, description, kind="image", feature="", status=None, **kw):
    m = {"id": mid, "kind": kind, "description": description, "filename": f"{mid}.png",
         "width": 800, "height": 800, "duration_ms": None, "created_at": 1.0, "feature": feature, **kw}
    if status is not None:
        m["status"] = status
    return m


# ---------- library: fields, filters, legacy items ----------

def test_legacy_item_without_feature_or_status_reads_as_active(isolated_media_library):
    lib = isolated_media_library
    m = lib.add("old.png", png(), "شاشة قديمة")
    m.pop("feature")
    m.pop("status")  # saved before the fields existed
    lib._save(m)
    got = lib.get(m["id"])
    assert got["feature"] == "" and got["status"] == "active" and is_active(got)
    assert [x["id"] for x in lib.list(status="active")] == [m["id"]]
    assert lib.list(status="hold") == []
    assert m["id"] in describe_for_ai([got])  # still offered to Claude, as before


def test_add_list_filter_and_update_feature_and_status(isolated_media_library):
    lib = isolated_media_library
    guide = lib.add("g.png", png(), "دليل مرقم", feature="guide")
    old = lib.add("o.png", png("black"), "دليل قديم", feature="guide", status="hold")
    rec = lib.add("r.png", png("red"), "تسجيل شاشة", feature="record-me")
    plain = lib.add("p.png", png("blue"), "بلا خاصية")
    assert (guide["feature"], guide["status"]) == ("guide", "active")
    assert (old["feature"], old["status"]) == ("guide", "hold") and not is_active(old)

    assert {m["id"] for m in lib.list(feature="guide")} == {guide["id"], old["id"]}
    assert {m["id"] for m in lib.list(feature="GUIDE")} == {guide["id"], old["id"]}  # case-insensitive
    assert [m["id"] for m in lib.list(feature="")] == [plain["id"]]
    assert [m["id"] for m in lib.list(status="hold")] == [old["id"]]
    assert {m["id"] for m in lib.list(feature="guide", status="active")} == {guide["id"]}

    # PATCH semantics at library level: hold -> active, feature set then cleared, omitted = keep
    assert lib.update(old["id"], status="active")["status"] == "active"
    assert lib.update(rec["id"], description="وصف جديد")["feature"] == "record-me"
    assert lib.update(rec["id"], feature="")["feature"] == ""
    with pytest.raises(MediaError):
        lib.update(rec["id"], status="archived")
    with pytest.raises(MediaError):
        lib.add("x.png", png(), "x", status="archived")


# ---------- automatic selection never picks hold ----------

def test_choose_best_image_skips_hold_and_legacy_still_wins():
    held = item("held", "لوحة الحملات الرئيسية", status="hold")
    legacy = item("legacy", "لوحة الحملات")  # no status key at all
    assert choose_best_image([held, legacy], "لوحة الحملات", "offer_square")["id"] == "legacy"
    assert choose_best_image([held], "لوحة الحملات", "offer_square") is None


def test_fill_scene_media_skips_hold_and_refills_a_held_pick():
    held = item("held", "شاشة رفع التسجيل", kind="video", status="hold")
    active = item("active", "شاشة أخرى", kind="video", status="active")
    legacy = item("legacy", "شاشة ثالثة", kind="video")
    out = fill_scene_media(["رفع التسجيل", "مشهد ثانٍ"], ["", ""], [held, active, legacy], "", [], [])
    assert "held" not in out and set(out) == {"active", "legacy"}
    # a scene already pointing at an item that was put on hold since is refilled, not rendered
    out = fill_scene_media(["رفع التسجيل"], ["held"], [held, active], "", [], [])
    assert out == ["active"]
    # nothing active left: the held pick is cleared rather than used
    assert fill_scene_media(["رفع التسجيل"], ["held"], [held], "", [], []) == [""]


def test_describe_for_ai_hides_hold_and_names_the_feature():
    held = item("held", "شاشة قديمة سرية", feature="guide", status="hold")
    active = item("active", "شاشة الدليل الجديدة", feature="guide", status="active")
    text = describe_for_ai([held, active])
    assert "held" not in text and "شاشة قديمة سرية" not in text
    assert "active" in text and "feature: guide" in text


def test_campaign_prompt_never_sees_hold_media(client, fake_llm, isolated_media_library):
    pid = make_project(client)
    active = isolated_media_library.add("new.png", png(), "شاشة الدليل الجديدة", project_id=pid, feature="guide")
    held = isolated_media_library.add("old.png", png("black"), "شاشة الدليل القديمة المحجوبة",
                                      project_id=pid, feature="guide", status="hold")
    fake_llm.responses.append(campaign_payload(n=1))
    assert client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).status_code == 201
    sent = fake_llm.calls[0].user_message
    assert active["id"] in sent and held["id"] not in sent and "المحجوبة" not in sent


# ---------- API: upload, GET filter, PATCH ----------

def test_media_api_feature_status_round_trip(client):
    pid = make_project(client)
    up = client.post("/api/v1/media", files={"file": ("g.png", png(), "image/png")},
                     data={"description": "دليل", "project_id": pid, "feature": "guide"})
    assert up.status_code == 201
    assert (up.json()["feature"], up.json()["status"]) == ("guide", "active")
    held = client.post("/api/v1/media", files={"file": ("o.png", png("black"), "image/png")},
                       data={"description": "قديم", "project_id": pid, "feature": "guide", "status": "hold"}).json()
    assert held["status"] == "hold"

    assert {m["id"] for m in client.get(f"/api/v1/media?project_id={pid}&feature=guide").json()} == \
        {up.json()["id"], held["id"]}
    assert [m["id"] for m in client.get(f"/api/v1/media?project_id={pid}&status=hold").json()] == [held["id"]]
    assert [m["id"] for m in client.get(f"/api/v1/media?project_id={pid}&feature=guide&status=active").json()] == \
        [up.json()["id"]]

    # hold -> activate, and feature edit, through PATCH; a description-only PATCH keeps both
    assert client.patch(f"/api/v1/media/{held['id']}", json={"status": "active"}).json()["status"] == "active"
    patched = client.patch(f"/api/v1/media/{held['id']}", json={"description": "وصف"}).json()
    assert (patched["feature"], patched["status"]) == ("guide", "active")
    assert client.patch(f"/api/v1/media/{held['id']}", json={"feature": ""}).json()["feature"] == ""

    # invalid values are refused, not silently stored
    assert client.patch(f"/api/v1/media/{held['id']}", json={"status": "archived"}).status_code == 422
    assert client.get(f"/api/v1/media?project_id={pid}&status=archived").status_code == 422
    assert client.post("/api/v1/media", files={"file": ("x.png", png(), "image/png")},
                       data={"project_id": pid, "status": "archived"}).status_code == 422


def test_feature_topic_screens_on_hold_are_never_offered_to_claude(client, fake_llm, isolated_media_library):
    """A1 review finding: prompt_block used to list a feature's assigned screen ids unfiltered,
    so a screen put on hold after assignment was still offered to Claude (validation would have
    rejected the pick, but 'never offered' is the contract)."""
    pid = make_project(client)
    active = isolated_media_library.add("new.png", png(), "شاشة سجّلني الجديدة", project_id=pid, feature="record-me")
    held = isolated_media_library.add("old.png", png("black"), "شاشة سجّلني القديمة", project_id=pid,
                                      feature="record-me", status="hold")
    rows = [{"title": "سجّلني", "pitch": "يسجّل شاشتك وأنت تشرح", "media_ids": [held["id"], active["id"]]}]
    assert client.put(f"/api/v1/projects/{pid}/brand", json={"name": "معين", "feature_topics": rows}).status_code == 200
    fake_llm.responses.append(campaign_payload(n=1))
    assert client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).status_code == 201
    sent = fake_llm.calls[0].user_message
    assert held["id"] not in sent and active["id"] in sent
