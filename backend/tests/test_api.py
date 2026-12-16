import copy
import uuid

from sqlalchemy.orm import sessionmaker

from app.models import Campaign, CampaignJob

GOOD_ITEM = {
    "type": "social_post", "platform": "instagram", "day_offset": 0,
    "headline": "عرض نهاية الأسبوع", "caption": "تعالوا مع العائلة", "cta": "اطلب الآن",
    "design": {"template_key": "offer_square", "fields": {"PRICE": "49 ريال"}},
}


def campaign_payload(n=2, **over):
    items = []
    for i in range(n):
        it = copy.deepcopy(GOOD_ITEM)
        it["day_offset"] = i
        items.append(it)
    data = {"name": "حملة نهاية الأسبوع", "objective": "increase_orders", "strategy": "s", "content_items": items}
    data.update(over)
    return data


def make_project(client):
    pid = client.post("/api/v1/projects", json={"name": "مطاعم المذاق"}).json()["id"]
    client.put(f"/api/v1/projects/{pid}/brand", json={"name": "المذاق", "tone": "ودية", "language": "ar"})
    client.put(f"/api/v1/projects/{pid}/audience", json={"demographics": "عائلات الرياض"})
    client.post(f"/api/v1/projects/{pid}/products", json={"name": "وجبة عائلية", "price": "49 ريال"})
    client.post(f"/api/v1/projects/{pid}/rules", json={"kind": "forbidden_word", "text": "مجاني"})
    return pid


REQ = {"objective": "increase_orders", "duration_days": 7, "post_count": 2, "platforms": ["instagram"]}


def test_project_lifecycle(client):
    pid = make_project(client)
    assert client.patch(f"/api/v1/projects/{pid}", json={"name": "X"}).json()["name"] == "X"
    assert client.post(f"/api/v1/projects/{pid}/archive").json()["status"] == "archived"
    assert client.get("/api/v1/projects").json() == []
    assert client.delete(f"/api/v1/projects/{pid}").status_code == 422  # the name must be typed to confirm
    assert client.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": "X"}).status_code == 204
    assert client.get(f"/api/v1/projects/{pid}").status_code == 404


def test_generate_campaign(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(body["items"]) == 2 and body["items"][0]["status"] == "ai_generated"
    sent = fake_llm.calls[0]
    assert "وجبة عائلية" in sent.user_message and "عائلات الرياض" in sent.stable_context


def test_async_campaign_is_idempotent_and_pollable(client, fake_llm, engine, monkeypatch):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    key = str(uuid.uuid4())
    headers = {"X-Async": "true", "Idempotency-Key": key}
    first = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}, headers=headers)
    second = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    with sessionmaker(engine, expire_on_commit=False)() as s:
        assert s.query(CampaignJob).count() == 1
    from app.ai import worker as campaign_worker
    monkeypatch.setattr(campaign_worker, "SessionLocal", sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(campaign_worker, "get_provider", lambda: fake_llm)
    assert campaign_worker.process_one() is True
    state = client.get(f"/api/v1/projects/{pid}/campaign-jobs/{first.json()['job_id']}").json()
    assert state["status"] == "completed" and state["campaign_id"]


def test_idempotency_key_never_answers_for_another_project(client, engine):
    """The same key sent for a second project is refused, not answered with the first project's job."""
    a, b = make_project(client), make_project(client)
    headers = {"X-Async": "true", "Idempotency-Key": "same-key"}
    first = client.post(f"/api/v1/projects/{a}/campaigns", json={**REQ, "post_count": 1}, headers=headers)
    assert first.status_code == 202
    other = client.post(f"/api/v1/projects/{b}/campaigns", json={**REQ, "post_count": 1}, headers=headers)
    assert other.status_code == 409 and first.json()["job_id"] not in other.text
    # the autopilot's key space is not the client's to use
    spoof = client.post(f"/api/v1/projects/{a}/campaigns", json={**REQ, "post_count": 1},
                        headers={"X-Async": "true", "Idempotency-Key": "autopilot:x"})
    assert spoof.status_code == 400
    with sessionmaker(engine, expire_on_commit=False)() as s:
        assert s.query(CampaignJob).count() == 1


def test_campaign_suggestion_avoids_previous_angle(client, session):
    pid = make_project(client)
    session.add(Campaign(project_id=uuid.UUID(pid), name="حملة قديمة", objective="increase_orders", brief="أنشئ حملة مشكلة وحل للعملاء", strategy="مشكلة وحل"))
    session.commit()
    response = client.get(f"/api/v1/projects/{pid}/campaign-suggestion")
    assert response.status_code == 200
    data = response.json()
    assert data["angle"] != "مشكلة وحل"
    assert data["tone"] and data["brief"] and data["used_campaigns"] == 1


def test_long_headline_is_compacted_for_platform(client, fake_llm):
    pid = make_project(client)
    payload = campaign_payload(n=1)
    payload["content_items"][0]["headline"] = "عنوان طويل جدًا لا ينبغي أن يظهر كاملًا داخل التصميم " * 3
    fake_llm.responses.append(payload)
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    assert r.status_code == 201, r.text
    headline = r.json()["items"][0]["headline"]
    assert len(headline) <= 60 and headline.endswith("…")


def test_campaign_redesigns_queue_all_editable_items(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    campaign = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()
    r = client.post(f"/api/v1/projects/{pid}/campaigns/{campaign['id']}/redesigns")
    assert r.status_code == 202 and r.json()["queued"] == 1 and not r.json()["errors"]


def test_invalid_output_is_repaired_once(client, fake_llm):
    pid = make_project(client)
    fake_llm.responses += [campaign_payload(n=1), campaign_payload()]
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    assert r.status_code == 201
    assert len(fake_llm.calls) == 2


def test_forbidden_word_rejected(client, fake_llm):
    pid = make_project(client)
    bad = campaign_payload()
    bad["content_items"][0]["caption"] = "توصيل مجاني"
    fake_llm.responses += [bad, bad]
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ)
    assert r.status_code == 502


def test_platform_caption_limit(client, fake_llm):
    pid = make_project(client)
    bad = campaign_payload()
    bad["content_items"][0]["platform"] = "x"
    bad["content_items"][0]["caption"] = "a" * 300
    fake_llm.responses += [bad, bad]
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "platforms": ["x"]})
    assert r.status_code == 502


def test_ai_run_recorded_and_transition_api(client, fake_llm, session):
    from app.models import AIRun
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload())
    body = client.post(f"/api/v1/projects/{pid}/campaigns", json=REQ).json()
    run = session.query(AIRun).one()
    assert run.status == "ok" and run.prompt_version == "campaign.v10"
    item = body["items"][0]["id"]
    assert client.post(f"/api/v1/content-items/{item}/transition", params={"to": "approved"}).status_code == 409
    assert client.post(f"/api/v1/content-items/{item}/transition", params={"to": "design_pending"}).status_code == 200


def test_setenv_replaces_in_place_and_cleans(tmp_path):
    from app import setenv

    env = tmp_path / ".env"
    env.write_bytes("﻿A=1\nLINKEDIN_CLIENT_ID =old\n# LINKEDIN_CLIENT_ID=comment\nLINKEDIN_CLIENT_ID=dup\n".encode())
    setenv.set_key(env, "LINKEDIN_CLIENT_ID", setenv.clean('  "86abc"  '))
    setenv.set_key(env, "LINKEDIN_CLIENT_SECRET", "s3")
    assert env.read_text(encoding="utf-8") == (
        "A=1\nLINKEDIN_CLIENT_ID=86abc\n# LINKEDIN_CLIENT_ID=comment\nLINKEDIN_CLIENT_SECRET=s3\n")
