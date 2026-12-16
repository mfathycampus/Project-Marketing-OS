"""The owner's voice charter: fixed first-person voice, convictions in turn, one light CTA, no price."""
import copy
import uuid

from app.content import voice
from app.models import ContentItem
from tests.test_api import GOOD_ITEM, REQ, campaign_payload, make_project

CHARTER = {
    "enabled": True,
    "persona": "أنا محمد، بنيت معين بنفسي",
    "convictions": [
        {"title": "ما أؤمن أن الخبرة تبقى في رأس واحد", "story": "نورة تعرف كل شيء ولا تكتب الطريقة"},
        {"title": "بنيت معين لأن وقتي كان يضيع", "story": "دليل يدوي يأخذ 6 إلى 7 ساعات"},
        {"title": "أريد الدليل بسيطًا، وبياناتك تبقى عندك", "story": ""},
        {"title": "  ", "story": "صف فارغ من النموذج"},
    ],
}


def with_voice(client, charter=CHARTER):
    pid = make_project(client)
    r = client.put(f"/api/v1/projects/{pid}/brand", json={"name": "معين", "voice_charter": charter})
    assert r.status_code == 200, r.text
    return pid


def voice_item(i, caption):
    it = copy.deepcopy(GOOD_ITEM)
    it.update(day_offset=i, headline=f"عنوان {i}", caption=caption, cta="جرّبه على مهمة وحدة")
    it["design"] = {"template_key": "quote_square", "fields": {}}
    return it


def test_charter_is_saved_and_kept_when_a_client_omits_it(client):
    pid = with_voice(client)
    client.put(f"/api/v1/projects/{pid}/brand", json={"name": "معين", "tone": "مباشرة"})  # older page
    saved = client.get(f"/api/v1/projects/{pid}/brand-brain").json()["brand"]["voice_charter"]
    assert saved["enabled"] and len(saved["convictions"]) == 4


def test_campaign_follows_the_voice(client, fake_llm, session):
    pid = with_voice(client)
    fake_llm.responses.append(campaign_payload(n=2, content_items=[
        voice_item(0, "6 ساعات راحت مني في دليل واحد."), voice_item(1, "كنت أسمع التسجيل لساعات.")]))
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    assert r.status_code == 201, r.text
    call = fake_llm.calls[0]
    assert "<owner_voice>" in call.stable_context and "بنيت معين لأن وقتي كان يضيع" in call.stable_context
    assert "صف فارغ" not in call.stable_context
    assert "49 ريال" not in call.user_message  # the price is never handed to the model
    assert "conviction: 1" in call.user_message and "conviction: 2" in call.user_message
    items = session.query(ContentItem).filter_by(project_id=uuid.UUID(pid)).order_by(ContentItem.day_offset).all()
    assert [it.design["conviction"] for it in items] == [1, 2]
    voice_keys = {k for k, _, _ in voice.VOICE_CTA_STYLES}
    assert all(it.design["cta_style"] in voice_keys for it in items)
    assert {it.design["hook_style"] for it in items} <= {k for k, _, _ in voice.VOICE_HOOK_STYLES}


def test_price_or_same_opening_goes_back_for_a_rewrite(client, fake_llm):
    pid = with_voice(client)
    bad = campaign_payload(n=2, content_items=[voice_item(0, "أنا شفت فريق يضيع وقته. السعر 49 ريال فقط"),
                                               voice_item(1, "أنا شفت مدير يعيد نفس الشرح.")])
    good = campaign_payload(n=2, content_items=[voice_item(0, "سؤال: كم مرة شرحت نفس المهمة؟"),
                                                voice_item(1, "اعتراف: كنت أكتب الأدلة بيدي.")])
    fake_llm.responses += [bad, good]
    assert client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).status_code == 201
    retry = str(fake_llm.calls[1].history)
    assert "price" in retry and "same words" in retry


def test_rotation_continues_from_the_last_post(client, fake_llm, session):
    pid = with_voice(client)
    for n in range(2):
        fake_llm.responses.append(campaign_payload(n=2, content_items=[
            voice_item(0, f"موقف {n} أول"), voice_item(1, f"سؤال {n} ثاني")]))
        assert client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).status_code == 201
    got = [it.design["conviction"] for it in
           session.query(ContentItem).filter_by(project_id=uuid.UUID(pid)).order_by(ContentItem.created_at)]
    assert sorted(got[:2]) == [1, 2] and 3 in got[2:]


def test_price_led_angle_is_skipped(client):
    pid = with_voice(client)
    from app.content.angles import ANGLES

    seen = set()
    for _ in range(len(ANGLES) + 1):
        seen.add(client.get(f"/api/v1/projects/{pid}/campaign-suggestion").json()["angle"])
    assert "عرض محدود" not in seen


def test_without_a_charter_nothing_changes(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())
    assert client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).status_code == 201
    call = fake_llm.calls[0]
    assert "<owner_voice>" not in call.stable_context and "49 ريال" in call.user_message
    assert "conviction:" not in call.user_message
