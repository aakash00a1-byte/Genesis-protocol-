"""Owner commands in plain language: no slash required, no guessing allowed.

The owner asked to stop typing ``/do`` and ``/approve``. These tests hold the
line between "the owner is talking" and "the owner is ordering": a work verb
parks an order, a question is status, and everything else is chat that must
reach the agent untouched. The merge gate stays explicit — "merge kar do" is
parked for the harness exactly as ``/approve`` is, never applied here.

The webhook and the web chat are both driven for real; only the queue paths are
redirected to tmp.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.updates import interpret_owner_message  # noqa: E402

OWNER_ID = 1863492058
STRANGER_ID = 999999
_SECRET = "test-webhook-secret"


@pytest.fixture(autouse=True)
def _isolate_admin_env(monkeypatch):
    monkeypatch.delenv("TELEGRAM_ADMIN_IDS", raising=False)
    monkeypatch.delenv("TELEGRAM_ADMIN_ID", raising=False)


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as appmod

    paths = {
        "TELEGRAM_REPLY_QUEUE": tmp_path / "replies.json",
        "TELEGRAM_COMMAND_QUEUE": tmp_path / "commands.json",
        "TELEGRAM_TASK_QUEUE": tmp_path / "tasks.json",
    }
    for name, path in paths.items():
        monkeypatch.setattr(appmod, name, str(path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", _SECRET)
    appmod.app.config["TESTING"] = True
    client = appmod.app.test_client()
    client.environ_base = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": _SECRET}
    client.paths = paths
    return client


def _read(client, key):
    path = Path(client.paths[key])
    if not path.exists():
        return []
    return json.loads(path.read_text())


def _post(client, text, sender=OWNER_ID):
    update = {
        "message": {
            "text": text,
            "from": {"id": sender, "first_name": "T"},
            "chat": {"id": sender, "type": "private"},
        }
    }
    resp = client.post(
        "/api/telegram/webhook", json=update,
        headers={"X-Telegram-Bot-Api-Secret-Token": _SECRET},
    )
    assert resp.status_code == 200, resp.data
    return resp.get_json()


# --------------------------------------------------------------------------
# The interpreter itself: an order, a question, or chat
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,verb",
    [
        ("ye bug fix karo", "do"),
        ("bhai is file ko fix karo", "do"),
        ("readme update kar do", "do"),
        ("test likho is module ka", "do"),
        ("model catalog verify karo", "do"),
        ("kitne pr pending hain", "tasks"),
        ("koi kaam pending hai kya", "tasks"),
        ("kya chal raha hai", "tasks"),
        ("kaam ka status batao", "tasks"),
        ("check karo kitne pr hain", "tasks"),
        ("merge kar do", "approve"),
        ("369 merge kar do", "approve"),
        ("approve #368", "approve"),
        ("is pr ko reject karo", "reject"),
        ("mat merge karo", "reject"),
        ("order cancel karo 12", "cancel"),
        ("cancel 12", "cancel"),
    ],
)
def test_the_owner_does_not_need_a_slash(text, verb):
    intent = interpret_owner_message(text)
    assert intent is not None, text
    assert intent.verb == verb, (text, intent)


@pytest.mark.parametrize(
    "text",
    [
        "hi",
        "hello genesis",
        "kya haal hai",
        "tum kaun ho",
        "thanks",
        "kal kya hua tha",
        "aisa mat karo",
        "",
    ],
)
def test_chat_is_not_an_order(text):
    """Every message that becomes an order starts an agent conversation."""
    assert interpret_owner_message(text) is None, text


def test_a_question_about_prs_is_status_not_work():
    """'check karo kitne pr hain' has a work verb and is still a question."""
    assert interpret_owner_message("check karo kitne pr hain").verb == "tasks"


def test_the_instruction_keeps_its_words_but_loses_the_address():
    intent = interpret_owner_message("bhai is file ko fix karo")
    assert intent.arg == "is file ko fix karo", intent.arg


# --------------------------------------------------------------------------
# Telegram: the same routing, on the real webhook
# --------------------------------------------------------------------------
def test_a_plain_sentence_parks_a_work_order(client, monkeypatch):
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", str(OWNER_ID))
    body = _post(client, "ye bug fix karo")
    assert body.get("queued") == "work-order", body
    orders = _read(client, "TELEGRAM_TASK_QUEUE")
    assert len(orders) == 1
    assert orders[0]["instruction"] == "ye bug fix karo"
    assert orders[0]["state"] == "queued"
    reply = _read(client, "TELEGRAM_REPLY_QUEUE")[0]["text"]
    assert f"#{orders[0]['id']}" in reply
    assert "ye bug fix karo" in reply, "the owner must see what was understood"


def test_plain_language_status_answers_from_the_queue(client, monkeypatch):
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", str(OWNER_ID))
    body = _post(client, "kitne kaam pending hain")
    assert body.get("queued") == "tasks", body
    assert _read(client, "TELEGRAM_TASK_QUEUE") == []
    reply = _read(client, "TELEGRAM_REPLY_QUEUE")[0]["text"]
    assert "work order" in reply.lower()


def test_merge_karo_parks_the_same_command_a_slash_would(client, monkeypatch):
    """The merge gate is not applied here: it is handed to the harness."""
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", str(OWNER_ID))
    body = _post(client, "369 merge kar do")
    assert body.get("queued") == "command", body
    assert [c["text"] for c in _read(client, "TELEGRAM_COMMAND_QUEUE")] == ["/approve 369"]


def test_a_stranger_gets_chat_not_an_order(client, monkeypatch):
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", str(OWNER_ID))
    _post(client, "ye bug fix karo", sender=STRANGER_ID)
    assert _read(client, "TELEGRAM_TASK_QUEUE") == [], "only the owner may order work"
    assert _read(client, "TELEGRAM_COMMAND_QUEUE") == []


def test_a_stranger_cannot_merge_by_talking(client, monkeypatch):
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", str(OWNER_ID))
    _post(client, "369 merge kar do", sender=STRANGER_ID)
    assert _read(client, "TELEGRAM_COMMAND_QUEUE") == []


def test_chat_still_reaches_the_agent(client, monkeypatch):
    """A greeting must not be swallowed by the command router."""
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", str(OWNER_ID))
    body = _post(client, "kya haal hai")
    assert body.get("queued") not in {"work-order", "command", "tasks"}, body
    assert _read(client, "TELEGRAM_TASK_QUEUE") == []


# --------------------------------------------------------------------------
# Web chat: same words, same result
# --------------------------------------------------------------------------
def test_web_chat_parks_a_plain_sentence(monkeypatch, tmp_path):
    import web.app as appmod

    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("GLUTEN_OWNER_IDS", str(1))

    reply = appmod._web_command_reply("ye bug fix karo", 1)

    assert reply and "Work order #" in reply, reply
    assert json.loads((tmp_path / "tasks.json").read_text())[0]["instruction"] == "ye bug fix karo"


def test_web_chat_answers_status_in_the_same_words(monkeypatch, tmp_path):
    import web.app as appmod

    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("GLUTEN_OWNER_IDS", str(1))

    assert appmod._web_command_reply("kitne kaam pending hain", 1) == appmod._tasks_reply()


def test_web_chat_leaves_chat_alone(monkeypatch):
    import web.app as appmod

    monkeypatch.setenv("GLUTEN_OWNER_IDS", str(1))
    assert appmod._web_command_reply("kya haal hai", 1) is None
    assert appmod._web_command_reply("aisa mat karo", 1) is None
