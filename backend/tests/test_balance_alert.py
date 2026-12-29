import hashlib

import pytest

from app.api import balance_alert_routes as bar
from app.config import settings

SECRET = "test-secret-not-real"
URL = "/api/v1/webhooks/balance-alert"
_REAL_SEND_EMAIL = bar._send_email


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(settings, "balance_alert_secret_hash",
                        hashlib.sha256(SECRET.encode()).hexdigest())
    monkeypatch.setattr(settings, "balance_alert_recipient", "hello@getmaeen.com")
    bar._last_sent.clear()
    sent = []
    monkeypatch.setattr(bar, "_send_email",
                        lambda subject, body: sent.append((subject, body)))
    return sent


def test_rejects_bad_secret(client, configured):
    r = client.post(URL, json={"kind": "balance_warn"},
                    headers={"x-alert-secret": "wrong"})
    assert r.status_code == 401 and configured == []


def test_disabled_without_hash(client, configured, monkeypatch):
    monkeypatch.setattr(settings, "balance_alert_secret_hash", "")
    r = client.post(URL, json={"kind": "balance_warn"},
                    headers={"x-alert-secret": SECRET})
    assert r.status_code == 503 and configured == []


def test_warn_sends_once_per_day_to_fixed_recipient(client, configured):
    body = {"kind": "balance_warn", "text": "الرصيد منخفض",
            "balance_usd": 9.9, "threshold_usd": 10,
            "recipient": "someone-else@example.com"}
    r = client.post(URL, json=body, headers={"x-alert-secret": SECRET})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "kind": "balance_warn", "deduped": False,
                        "recipient": "hello@getmaeen.com"}
    assert len(configured) == 1 and "10" in configured[0][0]
    r2 = client.post(URL, json=body, headers={"x-alert-secret": SECRET})
    assert r2.json()["deduped"] is True and len(configured) == 1


def test_critical_is_separate_from_warn(client, configured):
    for kind in ("balance_warn", "balance_critical"):
        r = client.post(URL, json={"kind": kind},
                        headers={"x-alert-secret": SECRET})
        assert r.json()["deduped"] is False
    assert len(configured) == 2


def test_unknown_kind_rejected(client, configured):
    r = client.post(URL, json={"kind": "spam"},
                    headers={"x-alert-secret": SECRET})
    assert r.status_code == 400 and configured == []


def test_smtp_unconfigured_fails_explicitly(monkeypatch):
    # autouse fixture mocks _send_email; restore the real one for this test
    monkeypatch.setattr(bar, "_send_email", _REAL_SEND_EMAIL)
    monkeypatch.setattr(settings, "smtp_username", "")
    monkeypatch.setattr(settings, "smtp_password", "")
    with pytest.raises(Exception) as exc:
        bar._send_email("s", "b")
    assert getattr(exc.value, "status_code", None) == 503


def test_webhook_path_is_public_but_secret_checked():
    from app.auth import is_public
    assert is_public("POST", URL)
    assert not is_public("POST", "/api/v1/webhooks/other")


def test_cap_and_anomaly_kinds_send(client, configured):
    for kind in ("cap", "cap80", "anomaly"):
        r = client.post(URL, json={"kind": kind, "text": "تنبيه"},
                        headers={"x-alert-secret": SECRET})
        assert r.status_code == 200 and r.json()["deduped"] is False
    assert len(configured) == 3


def test_test_alert_always_sends(client, configured):
    for _ in range(2):
        r = client.post(URL, json={"kind": "test"},
                        headers={"x-alert-secret": SECRET})
        assert r.json()["deduped"] is False
    assert len(configured) == 2
