"""Inputs that reach the AI, the scheduler or the database have sane bounds."""
from tests.test_api import REQ, make_project


def test_unknown_timezone_is_refused_up_front(client):
    bad = client.post("/api/v1/projects", json={"name": "x", "timezone": "Mars/Olympus"})
    assert bad.status_code == 422 and "منطقة زمنية" in bad.text
    pid = client.post("/api/v1/projects", json={"name": "x", "timezone": " Asia/Dubai "}).json()["id"]
    assert client.patch(f"/api/v1/projects/{pid}", json={"timezone": "Riyadh"}).status_code == 422
    assert client.patch(f"/api/v1/projects/{pid}", json={"timezone": "Europe/London"}).status_code == 200


def test_campaign_request_text_is_bounded(client):
    pid = make_project(client)
    url = f"/api/v1/projects/{pid}/campaigns"
    assert client.post(url, json={**REQ, "brief": "x" * 6001}).status_code == 422
    assert client.post(url, json={**REQ, "tone": "x" * 201}).status_code == 422
    assert client.post(url, json={**REQ, "objective": ""}).status_code == 422


def test_autopilot_brief_fits_the_limit():
    """The longest brief the autopilot builds must still pass the request validation."""
    from datetime import date, timedelta

    from app.ai.schemas import CampaignRequest
    from app.autopilot import planner

    class Cfg:
        guidance = "ت" * 2000  # the settings form allows up to 2000

    class Ins:
        template_scores = {}
        top_headlines = ["ع" * 60] * 5
        weak_headlines = ["ع" * 60] * 5
        recent_headlines = ["ع" * 60] * 10

    start = date(2030, 1, 1)
    slots = [start + timedelta(days=i) for i in range(30)]
    brief = planner.build_brief(("a", "b", "زاوية " * 40, "increase_orders"), Cfg(), Ins(), slots, start)
    CampaignRequest(objective="increase_orders", platforms=["instagram"], brief=brief)
