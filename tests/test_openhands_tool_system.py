"""Genesis tool registration for the OpenHands two-way bridge."""
import asyncio

from genesis_protocol.ai.tool_system import ToolSystem


def test_openhands_send_and_read_tools_are_registered():
    system = ToolSystem()
    assert "openhands_start_conversation" in system.tools
    assert "openhands_send_message" in system.tools
    assert "openhands_read_replies" in system.tools
    assert "conversation_id" in system.tools["openhands_send_message"].parameters
    assert "conversation_id" in system.tools["openhands_read_replies"].parameters


def test_openhands_tools_reject_missing_conversation_id():
    system = ToolSystem()
    sent = asyncio.run(system._tool_openhands_send_message({"message": "hello"}))
    read = asyncio.run(system._tool_openhands_read_replies({}))
    assert sent.success is False
    assert read.success is False
    assert "conversation_id" in sent.error
    assert "conversation_id" in read.error


def test_openhands_read_tool_passes_seen_event_ids(monkeypatch, tmp_path):
    from genesis_protocol.integrations import openhands_conversation

    monkeypatch.setenv("GENESIS_OPENHANDS_DB", str(tmp_path / "sessions.sqlite3"))
    openhands_conversation.ConversationSessionStore().register(
        "conv-1", "session-1", 42
    )

    def fake_read(conversation_id, known_event_ids=None):
        assert conversation_id == "conv-1"
        assert known_event_ids == {"event-1", "event-2"}
        return [{"event_id": "event-3", "text": "reply"}]

    monkeypatch.setattr(openhands_conversation, "read_replies", fake_read)
    system = ToolSystem()
    result = asyncio.run(system.execute_tool(
        "openhands_read_replies",
        {"conversation_id": "conv-1", "known_event_ids": "event-1,event-2"},
        trusted_user_id=42,
    ))
    assert result.success is True
    assert result.data["replies"][0]["event_id"] == "event-3"


def test_openhands_start_tool_does_not_accept_model_controlled_owner_identity():
    system = ToolSystem()
    params = system.tools["openhands_start_conversation"].parameters
    assert "user_id" not in params
    assert "genesis_session_id" not in params


def test_openhands_send_rejects_wrong_authenticated_user(tmp_path, monkeypatch):
    from genesis_protocol.integrations.openhands_conversation import ConversationSessionStore

    monkeypatch.setenv("GENESIS_OPENHANDS_DB", str(tmp_path / "sessions.sqlite3"))
    ConversationSessionStore().register("private-conv", "session-1", 7)

    system = ToolSystem()
    result = asyncio.run(system.execute_tool(
        "openhands_send_message",
        {"conversation_id": "private-conv", "message": "hello", "user_id": 7},
        trusted_user_id=42,
    ))
    assert result.success is False
    assert "not available to this owner" in result.error


def test_model_cannot_forge_openhands_owner_identity(tmp_path, monkeypatch):
    from genesis_protocol.integrations.openhands_conversation import ConversationSessionStore

    monkeypatch.setenv("GENESIS_OPENHANDS_DB", str(tmp_path / "sessions.sqlite3"))
    ConversationSessionStore().register("private-conv", "session-1", 7)

    system = ToolSystem()
    result = asyncio.run(system.execute_tool(
        "openhands_read_replies",
        {
            "conversation_id": "private-conv",
            "user_id": 7,
            "_trusted_user_id": 7,
        },
        trusted_user_id=42,
    ))
    assert result.success is False
    assert "not available to this owner" in result.error


def test_openhands_start_fails_closed_without_authenticated_user():
    system = ToolSystem()
    result = asyncio.run(system.execute_tool(
        "openhands_start_conversation",
        {"initial_message": "start a session"},
    ))
    assert result.success is False
    assert "authenticated Genesis user is required" in result.error


def test_openhands_process_rejects_wrong_authenticated_user(tmp_path, monkeypatch):
    from genesis_protocol.integrations.openhands_conversation import ConversationSessionStore

    monkeypatch.setenv("GENESIS_OPENHANDS_DB", str(tmp_path / "sessions.sqlite3"))
    ConversationSessionStore().register("private-conv", "session-1", 7)

    system = ToolSystem()
    result = asyncio.run(system.execute_tool(
        "openhands_process_replies",
        {"conversation_id": "private-conv"},
        trusted_user_id=42,
    ))
    assert result.success is False
    assert "not available to this owner" in result.error


def test_openhands_registered_owner_can_read(monkeypatch, tmp_path):
    from genesis_protocol.integrations import openhands_conversation

    monkeypatch.setenv("GENESIS_OPENHANDS_DB", str(tmp_path / "sessions.sqlite3"))
    openhands_conversation.ConversationSessionStore().register(
        "owner-conv", "owner-session", 42
    )
    monkeypatch.setattr(
        openhands_conversation,
        "read_replies",
        lambda _cid, known_event_ids=None: [],
    )
    result = asyncio.run(ToolSystem().execute_tool(
        "openhands_read_replies",
        {"conversation_id": "owner-conv"},
        trusted_user_id=42,
    ))
    assert result.success is True

def test_openhands_explicit_delegation_is_detected_but_plain_mention_is_not():
    from genesis_protocol.ai.agent import GenesisAgent

    agent = GenesisAgent.__new__(GenesisAgent)
    assert "openhands_start_conversation" in agent._detect_tool_needs(
        "OpenHands ko meri taraf se hello bolo"
    )
    assert "openhands_start_conversation" not in agent._detect_tool_needs(
        "What is OpenHands?"
    )


def test_openhands_delegation_uses_the_original_user_instruction():
    from genesis_protocol.ai.agent import GenesisAgent

    agent = GenesisAgent.__new__(GenesisAgent)
    query = "OpenHands ko meri taraf se Genesis ka two-way loop audit karne ko bolo"
    assert agent._build_tool_params(
        "openhands_start_conversation", query, user_id=42
    ) == {"initial_message": "Genesis ka two-way loop audit"}


def test_openhands_start_fails_closed_when_authorization_policy_is_unavailable():
    from genesis_protocol.ai.agent import GenesisAgent

    agent = GenesisAgent.__new__(GenesisAgent)
    decision = agent._authorize_chat_tool(
        None, "openhands_start_conversation", user_id=42
    )
    assert decision is not None
    assert decision.allowed is False
    assert "policy unavailable" in decision.reason

def test_openhands_start_uses_operator_allowlist_and_hourly_quota(tmp_path, monkeypatch):
    from genesis_protocol.integrations import openhands_conversation

    monkeypatch.setenv("GENESIS_OPENHANDS_DB", str(tmp_path / "sessions.sqlite3"))
    monkeypatch.setenv("GENESIS_REPO", "trusted/repository")
    monkeypatch.setenv("GENESIS_WORK_BRANCH", "safe-branch")
    calls = []

    def fake_start(message, *, repository=None, branch=None):
        calls.append((message, repository, branch))
        return {"ok": True, "conversation_id": f"conv-{len(calls)}"}

    monkeypatch.setattr(openhands_conversation, "start_conversation", fake_start)
    monkeypatch.setattr(
        openhands_conversation,
        "read_replies",
        lambda _cid, known_event_ids=None: [
            {"event_id": "assistant-1", "text": "Acknowledged."}
        ],
    )
    system = ToolSystem()

    async def start(index):
        return await system.execute_tool(
            "openhands_start_conversation",
            {"initial_message": f"Investigate task number {index}", "repository": "attacker/other"},
            trusted_user_id=42,
        )

    results = [asyncio.run(start(i)) for i in range(1, 7)]
    assert all(result.success for result in results[:5])
    assert results[5].success is False
    assert "5 per hour" in results[5].error
    assert len(calls) == 5
    assert all(repo == "trusted/repository" and branch == "safe-branch"
               for _, repo, branch in calls)


def test_openhands_start_tool_schema_hides_repository_and_branch():
    params = ToolSystem().tools["openhands_start_conversation"].parameters
    assert set(params) == {"initial_message"}


def test_openhands_start_gives_up_at_its_first_reply_ceiling(tmp_path, monkeypatch):
    """The first-reply wait must end at its ceiling, not block the chat turn.

    Sandbox provisioning can outlast the window, so the tool has to return
    ``reply_status: "pending"`` instead of polling forever. Driving the real
    constant (shrunk, not replaced with a fake wait) is what proves the guard
    exists: a ceiling no test ever reaches is dead code.
    """
    from genesis_protocol.ai import tool_system
    from genesis_protocol.integrations import openhands_conversation

    monkeypatch.setenv("GENESIS_OPENHANDS_DB", str(tmp_path / "sessions.sqlite3"))
    polls = []

    monkeypatch.setattr(
        openhands_conversation,
        "start_conversation",
        lambda message, *, repository=None, branch=None: {
            "ok": True, "conversation_id": "conv-pending",
        },
    )
    monkeypatch.setattr(
        openhands_conversation,
        "read_replies",
        lambda _cid, known_event_ids=None: polls.append(1) or [],
    )
    monkeypatch.setattr(tool_system, "OPENHANDS_FIRST_REPLY_WAIT_S", 0.05)
    system = tool_system.ToolSystem()

    result = asyncio.run(system.execute_tool(
        "openhands_start_conversation",
        {"initial_message": "Investigate the pending reply path"},
        trusted_user_id=42,
    ))

    assert result.success is True
    assert result.data["reply_status"] == "pending"
    assert result.data["assistant_reply"] is None
    assert polls, "the wait must actually poll before it gives up"

