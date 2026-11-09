"""Telegram set up from the System page (no file editing), and the reason an off-site backup failed."""
import json
from datetime import datetime, timezone

import pytest

from app import notify, setenv
from app.api import system_routes
from app.config import settings

TOKEN = "123456789:AAH-fake-token-for-tests"


@pytest.fixture
def env(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("APP_USER=admin\n", encoding="utf-8")
    monkeypatch.setattr(setenv, "ENV_FILES", (f, tmp_path / "backend.env"))
    monkeypatch.setattr(notify, "_ENV", (f, tmp_path / "backend.env"))
    monkeypatch.setattr(notify, "_cache", {"stamp": None, "vals": {}})
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    monkeypatch.setattr(settings, "telegram_chat_id", "")
    calls = []

    def fake(token, method, payload=None, timeout=10):
        calls.append((token, method, payload))
        if token != TOKEN:
            raise RuntimeError("Unauthorized")
        if method == "getMe":
            return {"username": "moeen_alerts_bot"}
        if method == "getUpdates":
            return [{"message": {"chat": {"id": 5551234, "first_name": "Mohammed", "type": "private"}}},
                    {"message": {"chat": {"id": 5551234, "first_name": "Mohammed", "type": "private"}}}]
        return {"message_id": 1}

    monkeypatch.setattr(notify, "tg_call", fake)
    return f, calls


def test_telegram_is_found_tested_then_saved(client, env):
    f, calls = env
    assert client.post("/api/v1/system/telegram/find", json={"token": "x" * 25}).status_code == 422  # bad token
    r = client.post("/api/v1/system/telegram/find", json={"token": f"bot{TOKEN} "}).json()
    assert r == {"bot": "moeen_alerts_bot", "chats": [{"id": "5551234", "name": "Mohammed", "type": "private"}]}
    assert client.get("/api/v1/system/status").json()["notifications"]["telegram"] is False
    r = client.post("/api/v1/system/telegram", json={"token": TOKEN, "chat_id": "5551234"})
    assert r.status_code == 200
    assert calls[-1][1] == "sendMessage" and calls[-1][2]["chat_id"] == "5551234"  # tested before saving
    text = f.read_text(encoding="utf-8")
    assert f"TELEGRAM_BOT_TOKEN={TOKEN}" in text and "TELEGRAM_CHAT_ID=5551234" in text and "APP_USER=admin" in text
    assert client.get("/api/v1/system/status").json()["notifications"]["telegram"] is True
    assert client.post("/api/v1/system/telegram/test").json() == {"sent": True}


def test_a_failed_test_message_saves_nothing(client, env, monkeypatch):
    f, _ = env
    def refuse(token, method, payload=None, timeout=10):
        if method == "sendMessage":
            raise RuntimeError("Bad Request: chat not found")
        return {"username": "b"}
    monkeypatch.setattr(notify, "tg_call", refuse)
    r = client.post("/api/v1/system/telegram", json={"token": TOKEN, "chat_id": "1"})
    assert r.status_code == 422 and "chat not found" in r.json()["detail"]
    assert "TELEGRAM" not in f.read_text(encoding="utf-8")


def test_workers_pick_up_keys_written_to_env_without_restart(env):
    f, _ = env
    assert notify.telegram() == ("", "")
    f.write_text(f"TELEGRAM_BOT_TOKEN='{TOKEN}'\nTELEGRAM_CHAT_ID=42\n", encoding="utf-8")
    import os
    os.utime(f, (1, 1))  # a different mtime from the first read
    assert notify.telegram() == (TOKEN, "42") and notify.enabled()


@pytest.mark.parametrize("error,word", [
    ('oauth2: "invalid_grant" "Token has been expired or revoked."', "reconnect mydrive:"),
    ("googleapi: Error 403: Rate Limit Exceeded, rateLimitExceeded", "Client ID"),
    ("googleapi: Error 403: The user's Drive storage quota has been exceeded., storageQuotaExceeded", "فضّي"),
    ("didn't find section in config file", "offsite-setup.sh"),
    ("no answer within 1800s (slow or rate-limited remote)", "backup.sh daily"),
    ("", "backup.sh daily"),
])
def test_backup_failure_is_explained(error, word):
    h = system_routes.backup_hint(error, "mydrive")
    assert word in h["fix"] + h["cmd"]


def test_system_page_shows_why_the_offsite_copy_failed(client, tmp_path, monkeypatch):
    f = tmp_path / "backup-status.json"
    f.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "kind": "daily", "offsite": "failed",
                             "files": 2, "remote": "gdrive", "error": 'ERROR : oauth2: "invalid_grant"'}))
    monkeypatch.setattr(system_routes, "BACKUP_STATUS", f)
    b = client.get("/api/v1/system/status").json()["backup"]
    assert b["ok"] is False and "reconnect gdrive:" in b["hint"]["cmd"] and "invalid_grant" in b["error"]
