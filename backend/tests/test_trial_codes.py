"""«اكتب تجربة في تعليق»: a new trial code per person from the app's activation server, sent privately; the
standing call to action at the end of every Facebook/Instagram caption; and the same line added as a comment on
older posts, which are then watched for «تجربة» comments."""
import json
import uuid
from datetime import timedelta

import httpx

from app import comments as svc
from app import trial_codes
from app.models import CommentRule, ContentItem, Publication, SocialComment
from app.publishing.service import caption_for
from tests.test_api import REQ, campaign_payload
from tests.test_comments import NOW, FakeMeta, _row, _setup, key  # noqa: F401 - key: the encryption key fixture
from tests.test_owner_voice import with_voice

LINE = "حمّل معين من هنا: https://getmaeen.com/ واكتب «تجربة» في تعليق وأبعت لك كود تفعيل التجربة المجانية 7 أيام."
SERVER = "https://license.getmaeen.com"
REAL_CLIENT = httpx.Client


class CodeServer:
    def __init__(self, status=200):
        self.status, self.calls, self.n = status, [], 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((str(request.url), request.headers.get("authorization"), json.loads(request.content)))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "رمز الإدارة غير صحيح."})
        self.n += 1
        return httpx.Response(200, json={"ok": True, "codes": [f"VTAW-AAAA-BBBB-CCCC-{self.n:04d}"]})

    def client(self):
        return REAL_CLIENT(transport=httpx.MockTransport(self.handler))


def _code_rule(client, pid, **kw):
    return client.post(f"/api/v1/projects/{pid}/comment-rules", json={
        "keyword": "تجربة",
        "message": "أهلًا! ده كود الخطة المجانية (30 دقيقة كل شهر):\n{code}\nحمّل معين من هنا: https://getmaeen.com/",
        "public_reply": "بعتنالك الكود في رسالة خاصة 📩", "code_server": SERVER, "code_key": "ADMIN", **kw})


def test_issue_asks_the_server_for_one_free_code():
    srv = CodeServer()
    code = trial_codes.issue(SERVER + "/", "ISSUE", 365, note="instagram · sara", http=srv.client(),
                             request_id="mos-123")
    assert code == "VTAW-AAAA-BBBB-CCCC-0001"
    url, auth, body = srv.calls[0]
    assert url == SERVER + "/admin/codes" and auth == "Bearer ISSUE"
    assert body["days"] == 365 and body["count"] == 1 and body["tier"] == "free"
    assert body["max_devices"] == 1 and body["managed"] is True and body["request_id"] == "mos-123"


def test_code_key_never_goes_to_a_non_allowlisted_server():
    import pytest
    for bad in ("https://evil.example", "http://license.getmaeen.com", "https://license.getmaeen.com.evil.example"):
        with pytest.raises(trial_codes.TrialCodeError):
            trial_codes.validate_server(bad)


def test_trial_comment_gets_its_own_code_once_per_person(client, session, fake_llm, monkeypatch):
    pid, iid, pub = _setup(client, session, fake_llm)
    r = _code_rule(client, pid)
    assert r.status_code == 201, r.text
    assert r.json()["gives_code"] and r.json()["has_code_key"] and "code_key" not in r.json()
    srv = CodeServer()
    monkeypatch.setattr(trial_codes.httpx, "Client", lambda **kw: srv.client())
    fake = FakeMeta({"M1": [_row("C1", "تجربه"), _row("C2", "عايز تجربة", author="ali"),
                            _row("C3", "تجربة لو سمحت")]})  # sara again: no second code
    assert svc.sync(session, uuid.UUID(pid), fake)["by_rule"] == 3
    # the code sits alone on its own direction-isolated line, Arabic and link untouched around it
    assert fake.dms[0][2] == ("أهلًا! ده كود الخطة المجانية (30 دقيقة كل شهر):\n"
                              "\u2066VTAW-AAAA-BBBB-CCCC-0001\u2069\nحمّل معين من هنا: https://getmaeen.com/")
    assert "\u2066VTAW-AAAA-BBBB-CCCC-0002\u2069" in fake.dms[1][2].splitlines()
    assert "{code}" not in fake.dms[0][2] and len(srv.calls) == 2
    c1 = session.query(SocialComment).filter_by(external_id="C1").one()
    assert c1.trial_code == "VTAW-AAAA-BBBB-CCCC-0001" and c1.status == "sent"
    assert session.query(SocialComment).filter_by(external_id="C3").one().dm_status == "skipped"


def test_code_server_refusal_is_explained_no_false_reply_and_retry_works(client, session, fake_llm, monkeypatch):
    pid, iid, pub = _setup(client, session, fake_llm)
    _code_rule(client, pid)
    srv = CodeServer(status=401)
    monkeypatch.setattr(trial_codes.httpx, "Client", lambda **kw: srv.client())
    fake = FakeMeta({"M1": [_row("C1", "تجربة")]})
    svc.sync(session, uuid.UUID(pid), fake)
    c = session.query(SocialComment).filter_by(external_id="C1").one()
    assert (c.status, c.dm_status) == ("failed", "failed") and "رمز الإصدار" in c.error
    assert fake.dms == [] and fake.replies == []  # never "we sent you the code" when nothing was sent
    srv.status = 200
    monkeypatch.setattr(svc, "_client", lambda c=None: fake)
    r = client.post(f"/api/v1/comments/{c.id}/retry")
    assert r.status_code == 200 and r.json()["status"] == "sent" and r.json()["trial_code"]
    assert len(fake.dms) == 1 and len(fake.replies) == 1


def test_a_code_rule_needs_its_server(client, session, fake_llm):
    pid, iid, pub = _setup(client, session, fake_llm)
    r = client.post(f"/api/v1/projects/{pid}/comment-rules", json={"keyword": "تجربة", "message": "كودك: {code}"})
    assert r.status_code == 422
    r = _code_rule(client, pid, code_server="http://insecure")
    assert r.status_code == 422
    r = _code_rule(client, pid, code_server="https://evil.example")
    assert r.status_code == 422
    r = _code_rule(client, pid, code_days=3650)
    assert r.status_code == 422


def test_standing_cta_ends_every_meta_caption_once(client, session, fake_llm):
    pid = with_voice(client, {"enabled": False, "standing_cta": LINE, "standing_cta_short": "اكتب «تجربة» بالتعليقات"})
    saved = client.get(f"/api/v1/projects/{pid}/brand-brain").json()["brand"]["voice_charter"]
    assert saved["standing_cta_since"]  # stamped by the server
    fake_llm.responses.append(campaign_payload(n=1))
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    assert r.status_code == 201, r.text
    assert "<standing_cta>" in fake_llm.calls[0].user_message
    item = session.get(ContentItem, uuid.UUID(r.json()["items"][0]["id"]))
    assert item.cta == "اكتب «تجربة» بالتعليقات"
    cap = caption_for(item, "instagram")
    assert cap.count("https://getmaeen.com/") == 1 and LINE in cap
    assert "getmaeen.com" not in caption_for(item, "linkedin")  # LinkedIn: permanently outside «تجربة»
    assert LINE in caption_for(item, "youtube") and LINE in caption_for(item, "tiktok")
    item.caption = item.caption + "\nhttps://getmaeen.com/"
    assert caption_for(item, "facebook").count("https://getmaeen.com/") == 1


def test_caption_line_can_be_switched_off(client, session, fake_llm):
    pid = with_voice(client, {"standing_cta": LINE, "standing_cta_in_caption": False})
    fake_llm.responses.append(campaign_payload(n=1))
    r = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1})
    item = session.get(ContentItem, uuid.UUID(r.json()["items"][0]["id"]))
    assert "getmaeen.com" not in caption_for(item, "instagram")


def test_every_post_new_and_old_gets_the_line_as_a_comment(client, session, fake_llm, monkeypatch):
    pid, iid, pub = _setup(client, session, fake_llm)
    pub.published_at = NOW - timedelta(days=40)  # past the 14 days comments are normally read
    session.commit()
    client.put(f"/api/v1/projects/{pid}/brand", json={"name": "معين", "voice_charter": {
        "standing_cta": LINE, "cta_backfill": True}})

    class Commenting(FakeMeta):
        posted = []

        def comment_on_post(self, platform, object_id, token, text):
            self.posted.append((platform, object_id, text))
            return "PC1"

    fake = Commenting({"M1": [_row("C1", "تجربة")]})
    assert svc.sync(session, uuid.UUID(pid), fake)["new"] == 0  # old post, no line yet: not read
    monkeypatch.setattr(svc, "_client", lambda c=None: fake)
    r = client.post(f"/api/v1/projects/{pid}/comments/cta-backfill").json()
    assert r["commented"] == 1 and r["state"] == {"on": True, "done": 1, "left": 0}
    assert fake.posted == [("instagram", "M1", LINE)]
    assert svc.backfill_cta(session, uuid.UUID(pid), fake)["commented"] == 0  # never twice
    assert svc.sync(session, uuid.UUID(pid), fake)["new"] == 1  # now watched
    p = session.get(Publication, pub.id)
    assert p.cta_comment_id == "PC1" and p.comments_checked_at is not None
    new = Publication(content_item_id=pub.content_item_id, project_id=pub.project_id, platform="facebook",
                      provider="meta", status="published", scheduled_at=NOW, published_at=NOW, external_id="F9")
    session.add(new)
    session.commit()
    assert svc.backfill_cta(session, uuid.UUID(pid), fake)["commented"] == 1  # a post published after the line too
    assert fake.posted[-1] == ("facebook", "F9", LINE)


def test_free_plan_tier_is_asked_for_when_chosen(client, session, fake_llm, monkeypatch):
    pid, iid, pub = _setup(client, session, fake_llm)
    # an old rule's 7 days is not allowed for the free plan: saved and issued as 365
    r = _code_rule(client, pid, code_tier="free", code_days=7)
    assert r.status_code == 201 and r.json()["code_tier"] == "free" and r.json()["code_days"] == 365
    srv = CodeServer()
    monkeypatch.setattr(trial_codes.httpx, "Client", lambda **kw: srv.client())
    svc.sync(session, uuid.UUID(pid), FakeMeta({"M1": [_row("C1", "تجربة")]}))
    body = srv.calls[0][2]
    assert body["tier"] == "free" and body["managed"] is True and body["days"] == 365
    assert body["max_days"] == 365 and "365" in body["plan"]
    assert _code_rule(client, pid, code_tier="gold").status_code == 422


def test_render_message_puts_code_on_its_own_isolated_line():
    code = "VTAW-AAAA-BBBB-CCCC-0001"
    iso = f"\u2066{code}\u2069"
    # the old inline template: code pulled onto its own line, wording and link preserved
    old = "أهلًا! كود تجربتك المجانية 7 أيام: {code}\nحمّل معين: https://getmaeen.com/"
    assert trial_codes.render_message(old, code) == \
        f"أهلًا! كود تجربتك المجانية 7 أيام:\n{iso}\nحمّل معين: https://getmaeen.com/"
    inline = "أهلًا! ده كودك: {code} حمّل معين من هنا: https://getmaeen.com/"
    assert trial_codes.render_message(inline, code) == \
        f"أهلًا! ده كودك:\n{iso}\nحمّل معين من هنا: https://getmaeen.com/"
    own = "أهلًا! ده كود الخطة المجانية (30 دقيقة كل شهر):\n{code}\nحمّل معين من هنا: https://getmaeen.com/"
    assert trial_codes.render_message(own, code) == own.replace("{code}", iso)
    assert trial_codes.render_message("من غير كود https://getmaeen.com/", code) == "من غير كود https://getmaeen.com/"


def test_free_code_is_always_365_days_and_trial_keeps_its_length():
    srv = CodeServer()
    trial_codes.issue(SERVER, "ISSUE", 7, http=srv.client(), tier="free")
    assert srv.calls[-1][2]["days"] == 365 and srv.calls[-1][2]["max_days"] == 365
    trial_codes.issue(SERVER, "ISSUE", 7, http=srv.client(), tier="trial")
    assert srv.calls[-1][2]["days"] == 7 and srv.calls[-1][2]["tier"] == "trial"
    assert trial_codes.effective_days(7, "free") == 365
    assert trial_codes.effective_days(None, "free") == 365
    assert trial_codes.effective_days(7, "trial") == 7


def test_daily_cap_stops_issuance_and_owner_is_notified(client, session, fake_llm, monkeypatch):
    from app import notify
    from app.config import settings
    pid, iid, pub = _setup(client, session, fake_llm)
    _code_rule(client, pid)
    srv = CodeServer()
    monkeypatch.setattr(trial_codes.httpx, "Client", lambda **kw: srv.client())
    monkeypatch.setattr(settings, "code_daily_cap", 1)
    notes = []
    monkeypatch.setattr(notify, "send", lambda text, link="": notes.append(text) or True)
    fake = FakeMeta({"M1": [_row("C1", "تجربة"), _row("C2", "تجربة", author="ali")]})
    svc.sync(session, uuid.UUID(pid), fake)
    assert len(srv.calls) == 1 and len(fake.dms) == 1
    c2 = session.query(SocialComment).filter_by(external_id="C2").one()
    assert c2.dm_status == "failed" and "حد أكواد اليوم" in c2.error and not c2.trial_code
    assert len(notes) == 1 and "VTAW-" not in notes[0]  # notified, without the code itself


def test_old_free_rule_still_saying_7_issues_365_and_heals(client, session, fake_llm, monkeypatch):
    pid, iid, pub = _setup(client, session, fake_llm)
    _code_rule(client, pid, code_tier="free", code_days=365)
    rule = session.query(CommentRule).one()
    rule.code_days = 7  # as saved before the free plan existed
    session.commit()
    srv = CodeServer()
    monkeypatch.setattr(trial_codes.httpx, "Client", lambda **kw: srv.client())
    svc.sync(session, uuid.UUID(pid), FakeMeta({"M1": [_row("C1", "تجربة")]}))
    assert srv.calls[0][2]["days"] == 365
    session.refresh(rule)
    assert rule.code_days == 365
