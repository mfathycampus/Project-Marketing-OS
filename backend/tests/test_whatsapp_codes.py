"""WhatsApp-bound free codes: ask for the number in DM, one code per number, code on WhatsApp."""
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import comments as svc
from app import whatsapp_codes
from app.config import settings
from app.designs.canva.crypto import encrypt
from app.models import CommentRule, Publication, SocialComment, SocialConnection, WhatsappCodeClaim
from tests.test_api import REQ, campaign_payload, make_project

NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", "k" * 40)
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "123456")
    monkeypatch.setattr(settings, "whatsapp_access_token", "WA-TOKEN")
    monkeypatch.setattr(settings, "whatsapp_code_template", "maeen_free_code")


def test_normalize_phone_forms():
    assert whatsapp_codes.normalize_phone("رقمي +966 56 832 3752") == "966568323752"
    assert whatsapp_codes.normalize_phone("0568323752") == "966568323752"
    assert whatsapp_codes.normalize_phone("568323752") == "966568323752"
    assert whatsapp_codes.normalize_phone("00966568323752") == "966568323752"
    assert whatsapp_codes.normalize_phone("٠٥٦٨٣٢٣٧٥٢") == "966568323752"
    assert whatsapp_codes.normalize_phone("+20 100 123 4567") == "201001234567"
    assert whatsapp_codes.normalize_phone("مفيش رقم هنا") is None
    assert whatsapp_codes.normalize_phone("12345") is None


class FakeMeta:
    def __init__(self, rows=None, threads=None):
        self.rows, self.threads = rows or {}, threads or []
        self.dms, self.sent, self.replies = [], [], []

    def comments(self, platform, object_id, token, limit=50):
        return self.rows.get(object_id, [])

    def reply_comment(self, platform, comment_id, token, text):
        self.replies.append((platform, comment_id, text))
        return f"R-{comment_id}"

    def private_reply(self, page_id, token, comment_id, text):
        self.dms.append((page_id, comment_id, text))
        return "MID"

    def conversations(self, page_id, token, platform="facebook", limit=25):
        return self.threads

    def send_message(self, page_id, token, recipient_id, text):
        self.sent.append((recipient_id, text))
        return "MID2"


def _row(cid, author, aid):
    return {"id": cid, "text": "تجربة", "author_name": author, "author_id": aid, "at": NOW.isoformat()}


def _setup(client, session, fake_llm):
    pid = make_project(client)
    fake_llm.responses.append(campaign_payload(n=1))
    iid = client.post(f"/api/v1/projects/{pid}/campaigns", json={**REQ, "post_count": 1}).json()["items"][0]["id"]
    p = uuid.UUID(pid)
    session.add(SocialConnection(project_id=p, platform="facebook", account_id="PAGE1",
                                 account_name="Moeen", token_enc=encrypt("T")))
    session.add(SocialConnection(project_id=p, platform="instagram", account_id="IG1",
                                 account_name="maeen_app", token_enc=encrypt("T")))
    pub = Publication(content_item_id=uuid.UUID(iid), project_id=p, platform="facebook", provider="meta",
                      status="published", scheduled_at=NOW, published_at=NOW - timedelta(days=1),
                      external_id="M1")
    session.add(pub)
    session.commit()
    r = client.post(f"/api/v1/projects/{pid}/comment-rules", json={
        "keyword": "تجربة", "message": "كودك: {code}", "public_reply": "بعتنالك رسالة خاصة 📩",
        "code_server": "https://license.getmaeen.com", "code_key": "ISSUE", "code_tier": "free",
        "require_whatsapp": True})
    assert r.status_code == 201 and r.json()["require_whatsapp"] is True
    return pid


def _code_http(issued):
    def handler(request):
        issued.append(request)
        return httpx.Response(200, json={"codes": [f"VTAW-CODE-{len(issued)}"]})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _wa_http(sent):
    def handler(request):
        import json
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_ask_number_then_code_on_whatsapp_once_per_number(client, session, fake_llm):
    pid = _setup(client, session, fake_llm)
    fake = FakeMeta({"M1": [_row("C1", "sara", "u-sara"), _row("C2", "sara2", "u-sara2")]})
    issued = []
    svc.sync(session, uuid.UUID(pid), fake)  # asks both for a number, issues nothing
    assert len(fake.dms) == 2 and all("رقم الواتساب" in d[2] for d in fake.dms)
    assert session.query(SocialComment).filter_by(whatsapp_status="awaiting").count() == 2
    assert issued == []

    # both answer with the SAME number from two accounts
    fake.threads = [
        {"participants": [{"id": "u-sara", "name": "sara"}, {"id": "PAGE1", "name": "Moeen"}],
         "messages": [{"id": "m1", "text": "رقمي 0568323752", "from_id": "u-sara", "at": NOW.isoformat()}]},
        {"participants": [{"id": "u-sara2", "name": "sara2"}, {"id": "PAGE1", "name": "Moeen"}],
         "messages": [{"id": "m2", "text": "+966568323752", "from_id": "u-sara2", "at": NOW.isoformat()}]},
    ]
    wa_sent = []
    res = svc.process_whatsapp_replies(session, fake, code_http=_code_http(issued), wa_http=_wa_http(wa_sent))
    assert res == {"sent": 1, "duplicate": 1, "failed": 0, "waiting": 0}
    assert len(issued) == 1  # one code only
    assert wa_sent[0]["to"] == "966568323752"
    assert wa_sent[0]["template"]["name"] == "maeen_free_code"
    assert wa_sent[0]["template"]["components"][0]["parameters"][0]["text"] == "VTAW-CODE-1"
    c1 = session.query(SocialComment).filter_by(external_id="C1").one()
    c2 = session.query(SocialComment).filter_by(external_id="C2").one()
    assert c1.whatsapp_status == "sent" and c1.trial_code == "VTAW-CODE-1"
    assert c2.whatsapp_status == "duplicate" and c2.trial_code is None
    assert session.query(WhatsappCodeClaim).count() == 1
    assert any("قبل كده" in t for _, t in fake.sent)  # duplicate told in DM
    # number stored encrypted + hashed, never plain
    assert "966568323752" not in (c1.whatsapp_enc or "") and len(c1.whatsapp_hash) == 64


def test_no_whatsapp_config_no_code_and_retry_after_config(client, session, fake_llm, monkeypatch):
    pid = _setup(client, session, fake_llm)
    fake = FakeMeta({"M1": [_row("C1", "ali", "u-ali")]})
    svc.sync(session, uuid.UUID(pid), fake)
    fake.threads = [{"participants": [{"id": "u-ali", "name": "ali"}],
                     "messages": [{"id": "m1", "text": "0501234567", "from_id": "u-ali",
                                   "at": NOW.isoformat()}]}]
    monkeypatch.setattr(settings, "whatsapp_access_token", "")
    issued = []
    res = svc.process_whatsapp_replies(session, fake, code_http=_code_http(issued), wa_http=_wa_http([]))
    assert res["failed"] == 1 and issued == []  # nothing issued, no DM fallback
    c = session.query(SocialComment).one()
    assert c.whatsapp_status == "failed" and "WHATSAPP_PHONE_NUMBER_ID" in c.error
    monkeypatch.setattr(settings, "whatsapp_access_token", "WA-TOKEN")
    wa_sent = []
    res = svc.process_whatsapp_replies(session, fake, code_http=_code_http(issued), wa_http=_wa_http(wa_sent))
    assert res["sent"] == 1 and len(issued) == 1 and wa_sent[0]["to"] == "966501234567"


def test_waiting_when_no_number_yet(client, session, fake_llm):
    pid = _setup(client, session, fake_llm)
    fake = FakeMeta({"M1": [_row("C1", "nora", "u-nora")]})
    svc.sync(session, uuid.UUID(pid), fake)
    fake.threads = [{"participants": [{"id": "u-nora", "name": "nora"}],
                     "messages": [{"id": "m1", "text": "حاضر", "from_id": "u-nora", "at": NOW.isoformat()}]}]
    res = svc.process_whatsapp_replies(session, fake)
    assert res == {"sent": 0, "duplicate": 0, "failed": 0, "waiting": 1}
    assert session.query(SocialComment).one().whatsapp_status == "awaiting"
