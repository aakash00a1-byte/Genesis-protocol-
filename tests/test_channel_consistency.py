"""Every channel must behave identically for the same message.

Web chat, the Telegram webhook and the Android app all reach the same agent
(`/api/chat` for web and Android, the webhook for Telegram). These tests drive
the two HTTP surfaces and compare what the user would see, so a greeting or an
IDLE status cannot drift between channels.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
ROOT = Path(__file__).resolve().parent.parent
WEBHOOK_SECRET = "test-webhook-secret"


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as appmod

    monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
    monkeypatch.setenv("GLUTEN_TURN_DB", str(tmp_path / "turns.json"))
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "1")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", WEBHOOK_SECRET)
    # /api/chat rate-limits at 100 rows per user per day in ``DATABASE``. Left
    # on the working-directory file, the suite stops passing after ~100 chat
    # turns in one day -- a green run that depends on how often it ran.
    monkeypatch.setattr(appmod, "DATABASE", str(tmp_path / "genesis.db"))
    appmod.init_db()
    monkeypatch.setattr(appmod, "TELEGRAM_REPLY_QUEUE", str(tmp_path / "replies.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "orders.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_COMMAND_QUEUE", str(tmp_path / "commands.json"))
    appmod.app.config["TESTING"] = True
    c = appmod.app.test_client()
    # The webhook fails closed without the shared secret, by design.
    c.environ_base = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": WEBHOOK_SECRET}
    return c


def _web_chat(client, message, user_id=1):
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["username"] = "someone"
        sess["role"] = "user"
    resp = client.post("/api/chat", json={"message": message})
    assert resp.status_code == 200, resp.data[:300]
    return (resp.get_json() or {}).get("response", "")


def _telegram(client, message, chat_id=555, path=None):
    resp = client.post(
        "/api/telegram/webhook",
        json={"message": {"text": message, "from": {"id": 555}, "chat": {"id": chat_id}}},
    )
    assert resp.status_code == 200
    replies = json.loads(Path(path).read_text()) if path and Path(path).exists() else []
    return replies[-1]["text"] if replies else ""


@pytest.mark.parametrize("message", ["hi", "namaste", "kya kar rahe ho"])
def test_web_and_telegram_agree(client, tmp_path, message):
    # A fresh user id and a fresh chat id, so neither side inherits language
    # from an earlier conversation: identical context must give identical text.
    web = _web_chat(client, message, user_id=8000)
    tg = _telegram(client, message, chat_id=8000, path=str(tmp_path / "replies.json"))
    assert web, "web chat returned nothing"
    assert tg, "telegram returned nothing"
    assert web.strip() == tg.strip(), f"{message!r}: web={web!r} telegram={tg!r}"


def test_greeting_is_on_mission_and_invents_nothing(client):
    text = _web_chat(client, "hi")
    assert "GLUTEN" in text
    assert "Genesis Protocol" in text
    # No invented activity, metrics or capabilities.
    for banned in ("cycle", "hypothesis", "verified", "%"):
        assert banned not in text.lower()


def test_idle_status_is_honest_on_every_channel(client, tmp_path):
    web = _web_chat(client, "kya kar rahe ho", user_id=8001)
    assert "IDLE" in web
    assert "kuch nahi chal raha" in web.lower()
    tg = _telegram(client, "kya kar rahe ho", chat_id=8001, path=str(tmp_path / "replies.json"))
    assert "IDLE" in tg
    # And an English speaker gets the same fact in English.
    english = _web_chat(client, "what are you doing", user_id=8002)
    assert "idle" in english.lower()


def test_android_posts_to_the_same_chat_endpoint():
    """A contract check: Android must not grow its own chat route."""
    source = (ROOT / "android/app/src/main/java/io/genesis/protocol/GenesisApi.kt").read_text()
    assert 'post("/api/chat"' in source
    assert "/api/telegram" not in source


def test_telegram_turns_are_remembered_per_chat(client, tmp_path):
    replies = str(tmp_path / "replies.json")
    _telegram(client, "hi", chat_id=601, path=replies)
    _telegram(client, "nahi", chat_id=601, path=replies)
    from genesis_protocol.ai.conversation import TurnStore

    store = TurnStore(path=str(tmp_path / "turns.json"))
    turns = store.recent("tg:601", limit=10)
    assert turns and turns[0]["role"] == "user"
    # The acknowledgement was answered as a continuation, not a new question.
    assert "?" not in _telegram(client, "hmm", chat_id=601, path=replies)
