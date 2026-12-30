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


@pytest.mark.parametrize("query,expected", [
    ("OpenHands ko do ki hello", "Hello"),
    ("OpenHands ko do ki PR 329 ka security audit karo",
     "PR 329 ka security audit karo"),
])
def test_the_phrasing_the_handoff_answer_recommends_also_sends(query, expected):
    """The answer tells owners to say "OpenHands ko do ki <kaam>"; it must work.

    "do" was not an action verb, so this phrasing fell through to the static
    answer and nothing was sent.
    """
    agent = GenesisAgent.__new__(GenesisAgent)

    assert "openhands_start_conversation" in agent._detect_tool_needs(query)
    params = agent._build_tool_params("openhands_start_conversation", query, user_id=1)
    assert params["initial_message"] == expected


def test_the_tool_result_text_uses_real_newlines():
    """It joined the lines with a literal backslash-n, so the model saw "\\n"."""
    agent = GenesisAgent.__new__(GenesisAgent)
    text = agent._format_tool_data("openhands_start_conversation", {
        "conversation_id": "abc123",
        "assistant_reply": {"text": "Hello!"},
    })

    assert "\\n" not in text
    assert text.splitlines() == [
        "OpenHands conversation started and registered.",
        "conversation_id: abc123",
        "Actual OpenHands assistant reply: Hello!",
    ]


@pytest.mark.parametrize("query", [
    "OpenHands kya hai?",
    "Tell me about OpenHands and its architecture",
    "I use OpenHands; how does it work?",
    "What can OpenHands do?",
])
def test_ordinary_openhands_mentions_stay_in_genesis_chat(query):
    agent = GenesisAgent.__new__(GenesisAgent)

    assert not agent._detect_openhands_delegation(query)
    assert "openhands_start_conversation" not in agent._detect_tool_needs(query)


@pytest.mark.parametrize("query, expected", [
    ("OpenHands ko meri taraf se hello msg bhejo", "Hello"),
    ("Meri taraf se OpenHands ko hello keh dena", "Hello"),
    ("OpenHands se meri taraf se baat shuru karo aur hello bolna", "Hello"),
    ("Can you tell OpenHands hello on my behalf?", "Hello"),
    ("Please start a conversation with OpenHands and say hello for me", "Hello"),
])
def test_hello_request_extracts_only_the_message(query, expected):
    agent = GenesisAgent.__new__(GenesisAgent)

    assert agent._detect_openhands_delegation(query)
    assert agent._build_tool_params(
        "openhands_start_conversation", query, user_id=1
    )["initial_message"] == expected


def test_free_form_delegated_task_is_preserved():
    agent = GenesisAgent.__new__(GenesisAgent)
    query = "OpenHands ko bolo PR 329 ka security audit kare aur findings mujhe bheje"

    assert agent._detect_openhands_delegation(query)
    payload = agent._build_tool_params(
        "openhands_start_conversation", query, user_id=1
    )["initial_message"]
    assert payload == "PR 329 ka security audit kare aur findings mujhe bheje"


def test_openhands_evidence_reaches_the_model_on_separate_lines():
    agent = GenesisAgent.__new__(GenesisAgent)

    received = agent._format_tool_data(
        "openhands_start_conversation",
        {"conversation_id": "conv-1", "assistant_reply": {"text": "Hello from OpenHands"}},
    )
    pending = agent._format_tool_data(
        "openhands_start_conversation", {"conversation_id": "conv-2"}
    )

    # The metadata and the real reply must be separate lines, or the model
    # reads the escaped text as part of the answer.
    assert "conversation_id: conv-1" in received.splitlines()
    assert (
        "Actual OpenHands assistant reply: Hello from OpenHands" in received.splitlines()
    )
    assert "conversation_id: conv-2" in pending.splitlines()
    assert any(
        line.startswith("OpenHands assistant reply is still pending")
        for line in pending.splitlines()
    )
    assert "\\n" not in received and "\\n" not in pending
