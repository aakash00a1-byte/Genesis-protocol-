"""GLUTEN asking OpenHands for work - bounded, honest, and never a merge.

No test here touches the network: `urllib.request.urlopen` is always replaced.
"""

import io
import json
import urllib.error

import pytest

from genesis_protocol.integrations import openhands_client


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.setattr(openhands_client, "_DISPATCHES", [])
    monkeypatch.setattr(openhands_client, "API_KEY", "key-for-tests")
    yield


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _ok(monkeypatch, body):
    seen = {}

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data)
        seen["auth"] = req.headers.get("Authorization")
        return _Resp(json.dumps(body).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return seen


def test_a_dispatch_starts_a_conversation_on_the_allowlisted_repo(monkeypatch):
    seen = _ok(monkeypatch, {"id": "task-123"})

    result = openhands_client.dispatch("fix the backup size cap in the mirror")

    assert result["ok"] is True
    assert result["task_id"] == "task-123"
    assert seen["url"].endswith("/api/v1/app-conversations")
    assert seen["body"]["selected_repository"] == openhands_client.REPO
    assert seen["auth"].startswith("Bearer ")
    assert "approve" in result["note"], "an instruction is not an approval"


def test_a_missing_key_is_reported_not_faked(monkeypatch):
    monkeypatch.setattr(openhands_client, "API_KEY", "")

    result = openhands_client.dispatch("fix the backup size cap in the mirror")

    assert result == {"ok": False, "reason": "OPENHANDS_API_KEY is not set"}


def test_a_rejected_key_names_the_rotation(monkeypatch):
    def refuse(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", refuse)

    result = openhands_client.dispatch("fix the backup size cap in the mirror")

    assert result["ok"] is False
    assert "rotate OPENHANDS_API_KEY" in result["reason"]
    assert "no" not in result["reason"], "the response body must never leak"


def test_an_unreachable_host_is_named(monkeypatch):
    def boom(req, timeout=None):
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr("urllib.request.urlopen", boom)

    result = openhands_client.dispatch("fix the backup size cap in the mirror")

    assert result["reason"] == "unreachable from this host"


def test_one_word_instructions_are_refused():
    assert openhands_client.dispatch("test")["ok"] is False
    assert openhands_client.dispatch("x" * 4000)["reason"].startswith("instruction over")


def test_the_hourly_cap_is_enforced(monkeypatch):
    _ok(monkeypatch, {"id": "t"})
    for _ in range(openhands_client.HOURLY_LIMIT):
        assert openhands_client.dispatch("write a regression test for the loop")["ok"] is True

    capped = openhands_client.dispatch("write a regression test for the loop")

    assert capped["ok"] is False
    assert "hourly cap" in capped["reason"]


def test_the_client_can_never_merge_or_deploy():
    status = openhands_client.status()

    assert status["can_merge"] is False
    assert status["can_deploy"] is False


def test_owner_voice_order_uses_tracked_actions_queue_not_direct_dispatch(monkeypatch):
    """Voice work orders must use the same result-tracked queue as Telegram /do."""
    import web.app as app_module
    from genesis_protocol.integrations.voice_commands import Intent

    queued = []
    direct_dispatches = []
    monkeypatch.setattr(app_module, "_append_task", lambda row: queued.append(row))
    monkeypatch.setattr(
        openhands_client, "dispatch",
        lambda text, timeout=30: direct_dispatches.append(text) or
        {"ok": False, "reason": "direct dispatch must not be used"},
    )

    reply = app_module._voice_execute(
        Intent(kind="work_order", arg="fix the mirror cap"), is_owner=True
    )

    assert len(queued) == 1
    assert queued[0]["state"] == "queued"
    assert queued[0]["instruction"] == "fix the mirror cap"
    assert direct_dispatches == [], "voice orders must not create an untracked conversation"
    assert "GitHub Actions worker" in reply
    assert "/tasks" in reply
    assert "/approve" in reply


def test_a_non_owner_cannot_dispatch(monkeypatch):
    import web.app as app_module
    from genesis_protocol.integrations.voice_commands import Intent

    monkeypatch.setattr(app_module, "_append_task", lambda row: None)
    called = []
    monkeypatch.setattr(openhands_client, "dispatch",
                        lambda text, timeout=30: called.append(text) or {"ok": True, "task_id": "x"})

    reply = app_module._voice_execute(Intent(kind="work_order", arg="fix the mirror cap"),
                                      is_owner=False)

    assert called == [], "a non-owner must never reach OpenHands"
    assert "queue me park ho gaya" in reply
