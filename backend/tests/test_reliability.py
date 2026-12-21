"""Runtime reliability: worker liveness, crash-safe campaign jobs, default auto-scheduling, brand-safe copy."""
import copy
import threading
import time
import uuid

from sqlalchemy.orm import sessionmaker

from app import heartbeat
from app.ai.orchestrator import find_forbidden, normalize_ar
from app.config import settings
from app.models import Campaign, CampaignJob, Publication
from tests.test_api import REQ, campaign_payload, make_project
from tests.test_designs import StubProvider


# ---------- worker heartbeat / readiness ----------
def _thread(stop: threading.Event) -> threading.Thread:
    t = threading.Thread(target=stop.wait, daemon=True)
    t.start()
    return t


def test_ready_reports_each_worker_and_flags_a_dead_one(client):
    stop = threading.Event()
    alive = _thread(stop)
    dead = threading.Thread(target=lambda: None)
    dead.start(); dead.join()
    heartbeat.register("t-alive", alive)
    heartbeat.register("t-dead", dead)
    try:
        r = client.get("/health/ready")
        assert r.status_code == 503
        body = r.json()
        assert body["status"] == "degraded"
        assert body["workers"]["t-alive"]["ok"] is True
        assert body["workers"]["t-dead"]["ok"] is False
        body = client.get("/health").json()  # liveness + the running version
        assert body["status"] == "ok"
        # "dev" outside a checkout; inside one (CI, the server) the 7-char HEAD commit
        assert body["version"] == "dev" or (
            len(body["version"]) == 7 and all(c in "0123456789abcdef" for c in body["version"])
        )
    finally:
        heartbeat.unregister("t-alive"); heartbeat.unregister("t-dead"); stop.set()


def test_idle_worker_goes_stale_but_busy_worker_does_not():
    stop = threading.Event()
    t = _thread(stop)
    heartbeat.register("t-slow", t, stale_after=1)
    try:
        later = time.monotonic() + heartbeat.STALE_AFTER_S + 5
        assert heartbeat.snapshot(later)["t-slow"]["ok"] is False  # no beat for too long while idle
        with heartbeat.busy("t-slow"):  # a long render / slow platform call is not a stall
            assert heartbeat.snapshot(later)["t-slow"]["ok"] is True
        assert heartbeat.snapshot()["t-slow"]["ok"] is True  # finishing a job counts as a beat
    finally:
        heartbeat.unregister("t-slow"); stop.set()


def test_publisher_loop_no_longer_runs_metrics_or_alerts():
    import inspect

    from app.publishing import worker

    src = inspect.getsource(worker.PublishingWorker)
    assert "refresh_metrics" not in src and "monitor_alerts" not in src
    assert "refresh_metrics" in inspect.getsource(worker.InsightsWorker)


# ---------- crash-safe campaign jobs ----------
def _job(client, fake_llm, engine, monkeypatch, payload):
    pid = make_project(client)
    fake_llm.responses.append(payload)
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1},
                    headers={"X-Async": "true", "Idempotency-Key": str(uuid.uuid4())})
    from app.ai import worker as campaign_worker

    maker = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(campaign_worker, "SessionLocal", maker)
    monkeypatch.setattr(campaign_worker, "get_provider", lambda: fake_llm)
    return pid, uuid.UUID(r.json()["job_id"]), maker, campaign_worker


def test_campaign_and_job_result_are_saved_in_one_commit(client, fake_llm, engine, monkeypatch):
    pid, job_id, maker, campaign_worker = _job(client, fake_llm, engine, monkeypatch, campaign_payload(n=1))
    from app.ai import orchestrator

    seen = {"commits": 0}
    real = orchestrator.AIOrchestrator.generate_campaign

    def spy(self, project_id, req, before_commit=None):
        commit = self.session.commit

        def counted():
            seen["commits"] += 1
            commit()

        self.session.commit = counted

        def check(campaign):
            before_commit(campaign)
            seen["commits_at_callback"] = seen["commits"]
        try:
            return real(self, project_id, req, before_commit=check)
        finally:
            del self.session.commit

    monkeypatch.setattr(orchestrator.AIOrchestrator, "generate_campaign", spy)
    assert campaign_worker.process_one() is True
    with maker() as s:
        job = s.get(CampaignJob, job_id)
        assert job.status == "completed" and job.campaign_id is not None
        assert s.get(Campaign, job.campaign_id) is not None
    # the job was marked complete before the campaign's commit, and that one commit saved both
    assert seen["commits"] - seen["commits_at_callback"] == 1


def test_failed_campaign_job_records_error_and_no_campaign(client, fake_llm, engine, monkeypatch):
    bad = campaign_payload(n=1)
    bad["content_items"] = []  # wrong item count, twice -> generation fails
    pid, job_id, maker, campaign_worker = _job(client, fake_llm, engine, monkeypatch, bad)
    fake_llm.responses.append(copy.deepcopy(bad))
    assert campaign_worker.process_one() is True
    with maker() as s:
        job = s.get(CampaignJob, job_id)
        assert job.status == "failed" and "content_items" in job.error
        assert s.query(Campaign).count() == 0


# ---------- the real default: approval schedules automatically ----------
def test_default_auto_schedule_on_approval_creates_publications(client, fake_llm, session, tmp_path, monkeypatch):
    from app.designs.service import DesignService
    from app.storage.local import LocalStorage

    monkeypatch.setattr(settings, "auto_schedule_on_approval", True)  # what users actually run
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=2))
    body = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 2, "start_date": "2030-01-05"}).json()
    storage = LocalStorage(str(tmp_path))
    for it in body["items"]:
        DesignService(session, StubProvider(), storage).generate(uuid.UUID(it["id"]))
    r = client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/approve-all")
    assert r.status_code == 200
    pubs = client.get(f"/api/v1/projects/{pid}/publications").json()
    assert len(pubs) == 2 and {p["status"] for p in pubs} == {"scheduled"}
    # approving again must not double-schedule
    client.post(f"/api/v1/projects/{pid}/campaigns/{body['id']}/approve-all")
    assert session.query(Publication).count() == 2


# ---------- brand-safe copy ----------
def test_arabic_normalization_catches_spelling_variants():
    assert normalize_ar("مجّاناً") == normalize_ar("مجانا")
    assert normalize_ar("الإطلاق") == normalize_ar("الاطلاق")
    assert normalize_ar("هديـــة") == normalize_ar("هديه")
    assert find_forbidden("احصل عليه مجّاناً اليوم", ["مجاني", "مجانا"]) == "مجانا"
    assert find_forbidden("عرض خاص", ["مجانا"]) is None


def test_forbidden_word_on_the_design_image_is_rejected(client, fake_llm):
    pid = make_project(client)  # forbids "مجاني"
    bad = campaign_payload(n=1)
    bad["content_items"][0]["design"]["fields"]["description"] = "توصيل مجّاني لكل الطلبات"
    fake_llm.responses += [bad, copy.deepcopy(bad)]
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    assert r.status_code == 502 and "forbidden" in r.json()["detail"]


def test_steps_template_never_gets_canned_copy(client, fake_llm):
    pid = make_project(client)
    bad = campaign_payload(n=1)
    item = bad["content_items"][0]
    item["design"]["template_key"] = "steps_square"
    item["caption"] = "جملة واحدة فقط"
    for k in ("step_1", "step_2", "step_3"):
        item["design"]["fields"][k] = ""
    good = copy.deepcopy(bad)
    good["content_items"][0]["design"]["fields"].update(step_1="اختر الوجبة", step_2="أضف العنوان", step_3="ادفع واستلم")
    fake_llm.responses += [bad, good]
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    assert r.status_code == 201
    fields = r.json()["items"][0]["design"]["fields"]
    assert [fields["step_1"], fields["step_2"], fields["step_3"]] == ["اختر الوجبة", "أضف العنوان", "ادفع واستلم"]
    assert "steps_square needs" in fake_llm.calls[1].history[-1]["content"]  # the model was asked to repair


# ---------- renderer on a machine without an Arabic font ----------
def test_pillow_renderer_works_without_any_truetype_font(monkeypatch):
    from app.designs import pillow_renderer as pr
    from app.designs.provider import DesignRequest

    monkeypatch.setattr(pr, "_font_path", lambda bold: None)
    monkeypatch.setattr(pr, "_FONTS_FOUND", None)
    monkeypatch.setattr(pr, "_cache", {})
    req = DesignRequest(template_key="offer_square", values={"headline": "عرض نهاية الأسبوع", "description": "وجبة عائلية",
                                                              "price": "49 ريال", "cta": "اطلب الآن"},
                        primary_color="#0F766E", secondary_color="#F59E0B", brand_name="المذاق", rtl=True)
    out = pr.PillowRenderer().render(req)
    assert out.png[:8] == b"\x89PNG\r\n\x1a\n"
    assert pr._use_raqm() is False  # falls back to pre-shaped text instead of crashing
