"""The voice jobs board: where each video in his voice is, and a retry for the ones that failed."""
import uuid

from app.models import ContentItem, DesignJob
from tests.test_variety_and_reuse import add_video, set_voice
from tests.test_api import make_project


def test_board_shows_a_failed_render_and_retries_it(client, fake_llm, session):
    pid = make_project(client)
    set_voice(client, pid, "clone")
    iid = add_video(client, fake_llm, pid, ["سطر واحد للفيديو"])
    session.add(DesignJob(content_item_id=uuid.UUID(iid), provider="html", idempotency_key=f"{iid}:x",
                          status="failed", attempts=2, error="تعذّر توليد 1 من سطور الفيديو بصوتك"))
    session.commit()
    board = client.get(f"/api/v1/projects/{pid}/voice/jobs").json()
    row = board["jobs"][0]
    assert row["item_id"] == iid and row["status"] == "failed" and row["retry"] and "تعذّر" in row["error"]
    assert row["attempts"] == 2 and board["sample"] is None
    r = client.post(f"/api/v1/content-items/{iid}/voice/retry")
    assert r.status_code == 200 and r.json()["status"] == "design_pending"
    assert client.get(f"/api/v1/projects/{pid}/voice/jobs").json()["jobs"][0]["status"] == "pending"
    assert client.post(f"/api/v1/content-items/{iid}/voice/retry").status_code == 409  # already queued


def test_retry_waits_for_my_lines_first(client, fake_llm, session):
    pid = make_project(client)
    set_voice(client, pid, "mine")
    iid = add_video(client, fake_llm, pid, ["سطر لسه ما اتسجلش"])
    r = client.post(f"/api/v1/content-items/{iid}/voice/retry")
    assert r.status_code == 409 and "تسجّلها" in r.json()["detail"]
    assert session.get(ContentItem, uuid.UUID(iid)).status == "ai_generated"
