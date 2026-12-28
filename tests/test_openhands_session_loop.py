"""Durable OpenHands collaboration-loop tests; all network calls are mocked."""
import asyncio

from genesis_protocol.integrations import openhands_conversation as bridge


class FakeResult:
    response = "Genesis verified the task and returned a result."


class FakeAgent:
    def __init__(self):
        self.calls = []

    async def process(self, message, *, chat_id, user_id, history):
        self.calls.append((message, chat_id, user_id, history))
        return FakeResult()


def test_session_and_processed_events_survive_store_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("GLUTEN_TURN_DB", str(tmp_path / "turns.json"))
    db_path = str(tmp_path / "sessions.sqlite3")
    store = bridge.ConversationSessionStore(db_path)
    store.register("conv-1", "genesis-session-1", 42)
    monkeypatch.setattr(
        bridge, "read_replies",
        lambda _cid: [{"event_id": "event-1", "text": "Investigate this issue."}],
    )
    sent = []
    monkeypatch.setattr(bridge, "send_message", lambda cid, msg: sent.append((cid, msg)) or {"ok": True})

    agent = FakeAgent()
    first = asyncio.run(bridge.process_pending_replies("conv-1", agent=agent, store=store))
    assert first["processed"] == [{"event_id": "event-1", "status": "replied"}]
    assert agent.calls[0][1:3] == ("genesis-session-1", 42)
    assert "untrusted message" in agent.calls[0][0]
    assert sent and sent[0][0] == "conv-1"

    # A new store instance simulates a process restart. The event is not replayed.
    restarted = bridge.ConversationSessionStore(db_path)
    second = asyncio.run(bridge.process_pending_replies("conv-1", agent=agent, store=restarted))
    assert second["processed"] == []
    assert len(agent.calls) == 1


def test_unregistered_conversation_fails_closed(tmp_path):
    store = bridge.ConversationSessionStore(str(tmp_path / "sessions.sqlite3"))
    try:
        asyncio.run(bridge.process_pending_replies("unknown", agent=FakeAgent(), store=store))
    except bridge.OpenHandsBridgeError as exc:
        assert "not registered" in str(exc)
    else:
        raise AssertionError("unregistered conversation must be rejected")


def test_failed_delivery_is_retryable_but_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("GLUTEN_TURN_DB", str(tmp_path / "turns.json"))
    store = bridge.ConversationSessionStore(str(tmp_path / "sessions.sqlite3"))
    store.register("conv-2", "genesis-session-2", 7)
    monkeypatch.setattr(
        bridge, "read_replies",
        lambda _cid: [{"event_id": "event-2", "text": "Check this."}],
    )
    attempts = {"count": 0}

    def fail_send(_cid, _msg):
        attempts["count"] += 1
        raise bridge.OpenHandsBridgeError("sandbox unavailable")

    monkeypatch.setattr(bridge, "send_message", fail_send)
    for _ in range(4):
        asyncio.run(bridge.process_pending_replies("conv-2", agent=FakeAgent(), store=store))
    # Immediate retries are suppressed by backoff, not hammered on every poll.
    assert attempts["count"] == 1

    with store._connect() as db:
        db.execute(
            "UPDATE openhands_events SET updated_at=datetime('now', '-1 minute') "
            "WHERE conversation_id=? AND event_id=?",
            ("conv-2", "event-2"),
        )
    asyncio.run(bridge.process_pending_replies("conv-2", agent=FakeAgent(), store=store))
    assert attempts["count"] == 2

    with store._connect() as db:
        db.execute(
            "UPDATE openhands_events SET updated_at=datetime('now', '-5 minutes') "
            "WHERE conversation_id=? AND event_id=?",
            ("conv-2", "event-2"),
        )
    asyncio.run(bridge.process_pending_replies("conv-2", agent=FakeAgent(), store=store))
    assert attempts["count"] == 3

    with store._connect() as db:
        db.execute(
            "UPDATE openhands_events SET updated_at=datetime('now', '-1 hour') "
            "WHERE conversation_id=? AND event_id=?",
            ("conv-2", "event-2"),
        )
    asyncio.run(bridge.process_pending_replies("conv-2", agent=FakeAgent(), store=store))
    assert attempts["count"] == 3


def test_session_daily_turn_cap_stops_open_ended_ping_pong(tmp_path):
    store = bridge.ConversationSessionStore(str(tmp_path / "sessions.sqlite3"))
    store.register("conv-cap", "genesis-session-cap", 9)
    with store._connect() as db:
        db.executemany(
            "INSERT INTO openhands_events(conversation_id,event_id,status) VALUES (?,?,'done')",
            [("conv-cap", f"done-{index}") for index in range(20)],
        )
    assert store.claim_event("conv-cap", "event-21") is False
