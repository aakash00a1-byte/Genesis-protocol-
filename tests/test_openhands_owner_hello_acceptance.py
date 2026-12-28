"""Natural-language acceptance contract for owner-directed OpenHands requests.

Examples here are test coverage, not a fixed command menu. The intent router
must understand equivalent Hindi/Hinglish/English phrasing and preserve the
actual task/message the owner wants sent.
"""
import pytest

from genesis_protocol.ai.agent import GenesisAgent


@pytest.mark.parametrize("query", [
    "OpenHands ko meri taraf se hello msg bhejo",
    "Meri taraf se OpenHands ko hello keh dena",
    "OpenHands se meri taraf se baat shuru karo aur hello bolna",
    "Can you tell OpenHands hello on my behalf?",
    "Please start a conversation with OpenHands and say hello for me",
])
def test_equivalent_natural_language_hello_requests_are_routed(query):
    agent = GenesisAgent.__new__(GenesisAgent)

    assert "openhands_start_conversation" in agent._detect_tool_needs(query)
    params = agent._build_tool_params("openhands_start_conversation", query, user_id=1)
    assert params["initial_message"] == "Hello"


def test_arbitrary_owner_task_is_preserved_not_replaced_with_a_fixed_option():
    agent = GenesisAgent.__new__(GenesisAgent)
    query = "OpenHands ko bolo PR 329 ka security audit kare aur findings mujhe bheje"

    assert "openhands_start_conversation" in agent._detect_tool_needs(query)
    params = agent._build_tool_params("openhands_start_conversation", query, user_id=1)
    assert "PR 329 ka security audit" in params["initial_message"]
