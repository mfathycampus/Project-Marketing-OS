"""Product features as content topics: each post / reel shows one feature in turn, with its own screens."""
import copy
import uuid
from collections import Counter

from app.content import topics
from app.models import ContentItem
from tests.test_api import GOOD_ITEM, REQ, campaign_payload, make_project
from tests.test_media_projects import png

FEATURES = [
    {"title": "الدليل المرقّم", "pitch": "ارفع فيديو ويطلع لك دليل بخطوات مرقمة"},
    {"title": "سجّلني", "pitch": "يسجّل شاشتك وأنت تشرح"},
    {"title": "التصدير", "pitch": "PDF وHTML وPowerPoint"},
    {"title": "الترجمة", "pitch": "الدليل بلغة ثانية", "enabled": False},
    {"title": " ", "pitch": "صف فارغ"},
]


def item(i, media_type="image", **design):
    it = copy.deepcopy(GOOD_ITEM)
    it.update(day_offset=i, headline=f"عنوان مختلف {i}", caption=f"نص مختلف رقم {i} عن ميزة", media_type=media_type)
    it["design"] = {"template_key": "quote_square", "fields": {}, **design}
    if media_type == "video":
        it["design"].setdefault("video_scenes", ["خطاف", "مشهد", "نتيجة"])
    return it


def test_assign_least_shown_first_and_never_repeats_before_all_shown():
    ts = [topics.FeatureTopic(title=t) for t in ("أ", "ب", "ج")]
    got = topics.assign(ts, 4, Counter({"أ": 3, "ب": 1}), {"أ": 0, "ب": 5})
    assert [t.title for t in got] == ["ج", "ب", "أ", "ج"]
    assert topics.assign([], 3) == []


def test_features_are_saved_kept_and_rotated(client, fake_llm, session, isolated_media_library):
    pid = make_project(client)
    shot = isolated_media_library.add("rec.png", png(), "شاشة سجّلني", project_id=pid)
    rows = copy.deepcopy(FEATURES)
    rows[1]["media_ids"] = [shot["id"]]
    assert client.put(f"/api/v1/projects/{pid}/brand", json={"name": "معين", "feature_topics": rows}).status_code == 200
    client.put(f"/api/v1/projects/{pid}/brand", json={"name": "معين", "tone": "مباشرة"})  # older page keeps them
    assert len(client.get(f"/api/v1/projects/{pid}/brand-brain").json()["brand"]["feature_topics"]) == 5

    fake_llm.responses.append(campaign_payload(n=3, content_items=[item(0), item(1, "video"), item(2)]))
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 3, "video_count": 1})
    assert r.status_code == 201, r.text
    msg = fake_llm.calls[0].user_message
    assert "<product_features>" in msg and "feature: سجّلني" in msg and "الترجمة" not in msg and "صف فارغ" not in msg
    items = session.query(ContentItem).filter_by(project_id=uuid.UUID(pid)).order_by(ContentItem.day_offset).all()
    assert sorted(it.design["feature"] for it in items) == sorted(["الدليل المرقّم", "سجّلني", "التصدير"])
    rec = next(it for it in items if it.design["feature"] == "سجّلني")
    if rec.media_type == "video":
        assert rec.design["video_media"] == [shot["id"]] * 3  # the reel shows the feature's own screen
    else:
        assert rec.design["fields"]["image_media_id"] == shot["id"]


def test_reel_gets_its_features_screens(isolated_media_library):
    a = topics.FeatureTopic(title="سجّلني", media_ids=["s1", "s2", "gone"])
    known = {"s1": "image", "s2": "video", "other": "image"}
    d = topics.apply_media({"video_scenes": ["1", "2", "3"], "video_media": ["other", "", ""]}, a, "video", known)
    assert d["video_media"] == ["s1", "s2", "s1"]  # none of its screens: replaced scene by scene
    d = topics.apply_media({"video_scenes": ["1", "2"], "video_media": ["s2", ""]}, a, "video", known)
    assert d["video_media"] == ["s2", "s1"]  # the model's pick stays, the empty slot is filled
    d = topics.apply_media({"fields": {}}, a, "image", known)
    assert d["fields"]["image_media_id"] == "s1"


def test_screens_must_belong_to_the_project(client, isolated_media_library):
    pid, other = make_project(client), make_project(client)
    theirs = isolated_media_library.add("x.png", png(), "x", project_id=other)
    r = client.put(f"/api/v1/projects/{pid}/brand",
                   json={"name": "معين", "feature_topics": [{"title": "سجّلني", "media_ids": [theirs["id"]]}]})
    assert r.status_code == 422


def test_without_features_nothing_changes(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())
    assert client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).status_code == 201
    assert "<product_features>" not in fake_llm.calls[0].user_message
