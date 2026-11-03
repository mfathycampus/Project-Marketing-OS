"""Errors are grouped and reported, requests carry an id, AI cost is counted and capped, status page."""
import logging
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db, notify, observability
from app.ai.costs import BudgetExceeded, check_budget, month_cost, run_cost
from app.config import settings
from app.main import app
from app.models import AIRun, ErrorEvent, PerformanceAlert
from tests.test_api import REQ, campaign_payload, make_project


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "send", lambda text, link="": out.append(text) or True)
    return out


def boom():
    raise ValueError("bad thing")


def test_same_error_is_counted_once_and_notified_once_per_hour(sent):
    for _ in range(3):
        try:
            boom()
        except ValueError as exc:
            observability.record("design-worker", "render failed", exc)
    with db.SessionLocal() as s:
        rows = s.scalars(select(ErrorEvent)).all()
    assert len(rows) == 1 and rows[0].count == 3 and "ValueError" in rows[0].detail
    assert len(sent) == 1 and "تكرر 1 مرة" in sent[0]


def test_log_exception_becomes_an_error_event(sent):
    handler = observability.ErrorRecorder()
    log = logging.getLogger("publisher-test")
    log.addHandler(handler)
    try:
        try:
            boom()
        except ValueError:
            log.exception("publisher loop error")
        log.error("plain line without exception")  # not recorded: already readable in the log
    finally:
        log.removeHandler(handler)
    with db.SessionLocal() as s:
        rows = s.scalars(select(ErrorEvent)).all()
    assert len(rows) == 1 and rows[0].source == "publisher-test" and "publisher loop error" in rows[0].message


def test_unhandled_error_answers_in_arabic_with_a_request_id(sent):
    from fastapi import APIRouter
    r = APIRouter()

    @r.get("/api/v1/_boom_for_test")
    def _b():
        boom()

    app.include_router(r)
    try:
        res = TestClient(app, raise_server_exceptions=False).get("/api/v1/_boom_for_test", headers={"X-Request-ID": "abc123"})
    finally:
        app.router.routes = [x for x in app.router.routes if getattr(x, "path", "") != "/api/v1/_boom_for_test"]
    assert res.status_code == 500 and "abc123" in res.json()["detail"] and res.headers["X-Request-ID"] == "abc123"
    with db.SessionLocal() as s:
        e = s.scalars(select(ErrorEvent)).one()
    assert e.request_id == "abc123" and e.source.startswith("web GET")
    assert TestClient(app).get("/health").headers["X-Request-ID"]  # every response carries one


def test_costs():
    assert run_cost("claude-sonnet-5-5", 1_000_000, 0, 0, 0) == 3.0
    assert run_cost("claude-opus-5-5", 0, 1_000_000, 0, 0) == 75.0
    assert run_cost("llama-3.3-70b", 10**6, 10**6, 0, 0) == 0.0  # free provider chain


def test_budget_stops_generation_and_warns(client, fake_llm, session, sent, monkeypatch):
    pid = make_project(client)
    monkeypatch.setattr(settings, "ai_monthly_budget_usd", 10.0)
    session.add(AIRun(project_id=uuid.UUID(pid), operation="x", prompt_version="v", model="claude-sonnet-5-5",
                      status="ok", input_tokens=2_000_000, output_tokens=200_000))  # 6 + 3 = 9 $
    session.commit()
    assert month_cost(session, uuid.UUID(pid)) == 9.0
    check_budget(session, uuid.UUID(pid))  # 90%: a warning, still allowed
    assert session.scalar(select(PerformanceAlert).where(PerformanceAlert.fingerprint.like("budget80:%")))
    session.add(AIRun(project_id=uuid.UUID(pid), operation="x", prompt_version="v", model="claude-sonnet-5-5",
                      status="ok", input_tokens=1_000_000))
    session.commit()
    with pytest.raises(BudgetExceeded):
        check_budget(session, uuid.UUID(pid))
    fake_llm.responses.append(campaign_payload(n=1))
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    assert r.status_code >= 400 and "سقف" in r.text
    # the admin raises this project's cap from the status page
    assert client.put(f"/api/v1/system/projects/{pid}/ai-budget", json={"ai_budget_usd": 50}).json()["ai_budget"] == 50
    check_budget(session, uuid.UUID(pid))


def test_status_page(client):
    make_project(client)
    d = client.get("/api/v1/system/status").json()
    assert {"version", "workers", "queues", "disk", "backup", "ai", "errors"} <= set(d)
    assert d["backup"]["known"] is False and d["ai"]["default_budget"] == settings.ai_monthly_budget_usd
    assert client.delete("/api/v1/system/errors").status_code == 204
