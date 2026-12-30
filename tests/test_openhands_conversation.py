"""Contract tests for the Genesis <-> OpenHands conversation bridge.

All HTTP is stubbed; these tests never spend API credits or touch a live sandbox.
"""
import io
import json
import time
import urllib.parse

import pytest

from genesis_protocol.integrations import openhands_conversation as bridge


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(bridge, "API_KEY", "test-cloud-key")


def fake_response(body):
    return Response(json.dumps(body).encode())


def test_send_message_posts_to_existing_conversation_then_triggers_run(monkeypatch):
    calls = []

    def urlopen(req, timeout=None):
        calls.append(req)
        if req.full_url.endswith("/api/v1/app-conversations?ids=conv-1"):
            return fake_response([{
                "id": "conv-1",
                "agent_server_url": "https://sandbox.example",
                "session_api_key": "sandbox-session-key",
            }])
        if req.full_url.endswith("/api/conversations/conv-1/events"):
            return fake_response({"id": "event-user-1"})
        if req.full_url.endswith("/api/conversations/conv-1/run"):
            return fake_response({"status": "started"})
        raise AssertionError(req.full_url)

    monkeypatch.setattr(bridge.urllib.request, "urlopen", urlopen)
    result = bridge.send_message("conv-1", "Genesis se follow-up")

    assert result["ok"] is True
    assert result["conversation_id"] == "conv-1"
    assert result["message_event_id"] == "event-user-1"
    assert len(calls) == 3
    event_req = calls[1]
    assert event_req.get_method() == "POST"
    assert event_req.headers["X-session-api-key"] == "sandbox-session-key"
    assert json.loads(event_req.data) == {
        "role": "user",
        "content": [{"type": "text", "text": "Genesis se follow-up"}],
        "run": False,
    }
    assert calls[2].full_url.endswith("/run")


def test_read_replies_returns_only_new_assistant_message_events(monkeypatch):
    def urlopen(req, timeout=None):
        assert "/api/v1/conversation/conv-1/events/search?" in req.full_url
        return fake_response({"items": [
            {"id": "u1", "kind": "MessageEvent", "source": "user",
             "message": {"content": [{"text": "user input"}]}},
            {"id": "a1", "kind": "MessageEvent", "source": "assistant",
             "message": {"content": [{"type": "text", "text": "Genesis ko jawab"}]}},
            {"id": "t1", "kind": "ActionEvent", "source": "agent"},
            {"id": "a2", "kind": "MessageEvent", "source": "assistant",
             "message": {"content": [{"text": "Second reply"}]}},
        ]})

    monkeypatch.setattr(bridge.urllib.request, "urlopen", urlopen)
    replies = bridge.read_replies("conv-1", known_event_ids={"a1"})

    assert replies == [{"event_id": "a2", "text": "Second reply", "timestamp": None}]


def test_read_replies_parses_the_live_llm_message_shape(monkeypatch):
    # Shape captured from a real Cloud conversation: the text lives under
    # llm_message, not under message, and the agent source is "agent".
    def urlopen(req, timeout=None):
        assert "/api/v1/conversation/conv-1/events/search?" in req.full_url
        return fake_response({"items": [
            {"id": "u1", "kind": "MessageEvent", "source": "user",
             "llm_message": {"role": "user",
                             "content": [{"type": "text", "text": "Hello"}]}},
            {"id": "a1", "kind": "MessageEvent", "source": "agent",
             "llm_message": {"role": "assistant",
                             "content": [{"type": "text",
                                          "text": "Hello! I'm ready to help."}]}},
        ]})

    monkeypatch.setattr(bridge.urllib.request, "urlopen", urlopen)
    replies = bridge.read_replies("conv-1")

    assert replies == [{"event_id": "a1", "text": "Hello! I'm ready to help.",
                        "timestamp": None}]


def test_invalid_conversation_and_empty_or_oversized_messages_are_rejected():
    with pytest.raises(bridge.OpenHandsBridgeError, match="invalid conversation_id"):
        bridge.read_replies("../other")
    with pytest.raises(bridge.OpenHandsBridgeError, match="message is empty"):
        bridge.send_message("conv-1", " ")
    with pytest.raises(bridge.OpenHandsBridgeError, match="exceeds"):
        bridge.send_message("conv-1", "x" * (bridge.MAX_MESSAGE_CHARS + 1))


def test_run_failure_reports_message_was_saved_to_prevent_duplicate_retry(monkeypatch):
    def urlopen(req, timeout=None):
        if req.full_url.endswith("/api/v1/app-conversations?ids=conv-1"):
            return fake_response([{
                "id": "conv-1",
                "agent_server_url": "https://sandbox.example",
                "session_api_key": "session",
            }])
        if req.full_url.endswith("/events"):
            return fake_response({"id": "saved-event"})
        raise OSError("sandbox offline")

    monkeypatch.setattr(bridge.urllib.request, "urlopen", urlopen)
    with pytest.raises(bridge.OpenHandsBridgeError, match="message_saved=True"):
        bridge.send_message("conv-1", "Please continue the investigation")


def test_missing_cloud_key_fails_closed(monkeypatch):
    monkeypatch.setattr(bridge, "API_KEY", "")
    with pytest.raises(bridge.OpenHandsBridgeError, match="not configured"):
        bridge.read_replies("conv-1")



def test_start_conversation_resolves_start_task_to_real_conversation_id(monkeypatch):
    calls = []

    def urlopen(req, timeout=None):
        calls.append(req.full_url)
        if req.full_url.endswith("/api/v1/app-conversations"):
            return fake_response({"id": "start-task-9"})
        if "start-tasks?ids=start-task-9" in req.full_url:
            return fake_response([{
                "id": "start-task-9",
                "status": "READY",
                "app_conversation_id": "conversation-real-9",
                "sandbox_id": "sandbox-9",
            }])
        raise AssertionError(req.full_url)

    monkeypatch.setattr(bridge.urllib.request, "urlopen", urlopen)
    result = bridge.start_conversation("Genesis asks OpenHands to investigate.", poll_interval=0.2)

    assert result["conversation_id"] == "conversation-real-9"
    assert result["start_task_id"] == "start-task-9"
    assert len(calls) == 2


def test_start_conversation_gives_up_at_its_wall_clock_ceiling(monkeypatch):
    """A start-task that never becomes READY must stop at the deadline.

    Without the ceiling the poll loop would keep calling OpenHands for as long
    as the process lives, so the timeout branch is the thing worth tripping.
    """
    polls = []

    def urlopen(req, timeout=None):
        if req.full_url.endswith("/api/v1/app-conversations"):
            return fake_response({"id": "start-task-stuck"})
        if "start-tasks?ids=start-task-stuck" in req.full_url:
            polls.append(req.full_url)
            return fake_response([{"id": "start-task-stuck", "status": "PENDING"}])
        raise AssertionError(req.full_url)

    clock = [0.0]

    def monotonic():
        return clock[0]

    def sleep(seconds):
        clock[0] += max(seconds, 1.0)

    monkeypatch.setattr(bridge.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "monotonic", monotonic)
    monkeypatch.setattr(time, "sleep", sleep)

    with pytest.raises(bridge.OpenHandsBridgeError, match="startup timed out"):
        bridge.start_conversation("Genesis asks OpenHands to investigate.",
                                  timeout=5, poll_interval=1.0)

    assert polls, "it must poll before giving up"
    assert len(polls) <= 6, "the ceiling must stop the loop, not just log it"
    assert clock[0] >= 5, "it gives up only after the deadline has passed"

def test_register_cannot_reassign_conversation_to_another_user(tmp_path):
    store = bridge.ConversationSessionStore(str(tmp_path / "sessions.sqlite3"))
    store.register("shared-conv", "session-owner-1", 11)
    try:
        store.register("shared-conv", "session-owner-2", 22)
    except bridge.OpenHandsBridgeError as exc:
        assert "different Genesis owner" in str(exc)
    else:
        raise AssertionError("conversation ownership must be immutable")
    assert store.get("shared-conv")["user_id"] == 11
