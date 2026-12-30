"""/do, /cancel and /tasks must behave the same on the web chat as on Telegram.

Observed live: typing "/do Hello" in the web chat reached the model, which
answered "I can't treat '/do Hello' as a coding task" instead of parking the
order. Telegram parses these commands before the model; the web chat did not.

These tests drive the real Flask route.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def appmod(tmp_path, monkeypatch):
    import web.app as mod

    monkeypatch.setattr(mod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(mod, "TELEGRAM_REPLY_QUEUE", str(tmp_path / "replies.json"))
    monkeypatch.setattr(mod, "TELEGRAM_COMMAND_QUEUE", str(tmp_path / "commands.json"))
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "1")
    mod.app.config["TESTING"] = True
    return mod


@pytest.fixture
def client(appmod):
    c = appmod.app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "owner"
        sess["role"] = "admin"
    return c


def _post(client, message):
    return client.post("/api/chat", json={"message": message})


def test_do_parks_an_order_instead_of_reaching_the_model(client, appmod):
    body = _post(client, "/do Hello").get_json()

    assert body["provider"] == "command", body
    assert "Work order" in body["response"]
    queue = json.loads(Path(appmod.TELEGRAM_TASK_QUEUE).read_text())
    assert queue[-1]["instruction"] == "Hello"
    assert queue[-1]["state"] == "queued"


def test_tasks_lists_the_parked_order(client):
    _post(client, "/do fix the failing test")

    body = _post(client, "/tasks").get_json()

    assert body["provider"] == "command"
    assert "fix the failing test" in body["response"]


def test_a_non_owner_is_refused(appmod):
    c = appmod.app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = 2
        sess["username"] = "guest"
        sess["role"] = "user"

    body = _post(c, "/do Hello").get_json()

    assert body["provider"] == "command"
    assert "sirf owner" in body["response"]


def test_a_normal_message_is_not_a_command(appmod):
    assert appmod._web_command_reply("OpenHands kya hai?", 1) is None
    assert appmod._web_command_reply("hello", 1) is None
