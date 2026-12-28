"""Acceptance contract for owner-directed OpenHands hello commands.

These tests intentionally describe the user-facing behavior, not just the
lower-level mocked HTTP bridge. The implementation must route this command
before generic greeting handling and must send the extracted message, not the
whole instruction, to OpenHands.
"""
from genesis_protocol.ai.agent import GenesisAgent


def test_owner_hello_command_is_routed_to_openhands_before_greeting():
    agent = GenesisAgent.__new__(GenesisAgent)

    query = "OpenHands ko meri taraf se hello msg bhejo"

    assert "openhands_start_conversation" in agent._detect_tool_needs(query)
    params = agent._build_tool_params("openhands_start_conversation", query, user_id=1)
    assert params["initial_message"] == "Hello"


def test_english_owner_hello_command_extracts_only_the_message():
    agent = GenesisAgent.__new__(GenesisAgent)

    query = "Send OpenHands a hello message on my behalf"

    params = agent._build_tool_params("openhands_start_conversation", query, user_id=1)
    assert params["initial_message"] == "Hello"
