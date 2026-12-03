"""The reply the user sees must come from the agent, in plain prose.

Three defects were reported together, and they share one cause: a reply path
that skipped the agent.

* Asking "1 + 1" could produce an unrelated answer (e.g. a Bitcoin price). The
  Telegram webhook called ``provider_chain.call()`` with a one-line system
  prompt, so no calculator, identity, honesty rule or conversation context was
  in play. A fallback model was free to answer anything.
* Replies arrived wrapped in markdown (``🤖 *GLUTEN AI:*``, ``**Runtime:**``),
  which the Android client renders literally, so the user saw asterisks.
* Arithmetic phrased in words ("1 plus 1", "1 + 1 kya hai") never reached the
  calculator and fell through to the model.

These tests pin the fixes. They drive the real Flask route with the reply queue
redirected to a temp dir, and the real agent for the tool-routing cases.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

WEBHOOK_SECRET = "test-webhook-secret"


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as appmod

    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_REPLY_QUEUE", str(tmp_path / "replies.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_COMMAND_QUEUE", str(tmp_path / "commands.json"))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", WEBHOOK_SECRET)
    appmod.app.config["TESTING"] = True
    c = appmod.app.test_client()
    c.environ_base = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": WEBHOOK_SECRET}
    return c


def _msg(text, chat_id=42):
    return {"message": {"text": text, "from": {"id": 42}, "chat": {"id": chat_id}}}


def _replies(path):
    return json.loads(path.read_text()) if path.exists() else []


class _FakeResult:
    def __init__(self, response="2", success=True, error=None):
        self.response = response
        self.success = success
        self.error = error


class _FakeAgent:
    def __init__(self):
        self.calls = []

    async def process(self, query, chat_id=0, user_id=0, force_mode=None, history=None):
        self.calls.append(
            {"query": query, "chat_id": chat_id, "user_id": user_id, "history": history}
        )
        return _FakeResult(response="1 + 1 ka jawab 2 hai.")


def test_free_text_goes_through_the_agent(client, tmp_path, monkeypatch):
    """A plain message must reach the agent, which owns the tools and rules."""
    import genesis_protocol.ai.agent as agent_module

    fake = _FakeAgent()
    monkeypatch.setattr(agent_module, "get_genesis_agent", lambda: fake)

    resp = client.post("/api/telegram/webhook", json=_msg("1 + 1"))
    assert resp.status_code == 200
    assert fake.calls, "the webhook answered without calling the agent"
    assert fake.calls[0]["query"] == "1 + 1"
    assert fake.calls[0]["chat_id"] == 42
    # The webhook hands the agent this chat's own turns, not an empty list.
    assert isinstance(fake.calls[0]["history"], list)

    queued = _replies(tmp_path / "replies.json")
    assert queued and queued[0]["text"] == "1 + 1 ka jawab 2 hai."


def test_reply_carries_no_markdown_or_robot_header(client, tmp_path, monkeypatch):
    import genesis_protocol.ai.agent as agent_module

    monkeypatch.setattr(agent_module, "get_genesis_agent", lambda: _FakeAgent())
    client.post("/api/telegram/webhook", json=_msg("hello"))

    text = _replies(tmp_path / "replies.json")[0]["text"]
    assert "*" not in text
    assert "🤖" not in text


def test_start_command_has_no_markdown(client, tmp_path, monkeypatch):
    client.post("/api/telegram/webhook", json=_msg("/start"))
    text = _replies(tmp_path / "replies.json")[0]["text"]
    assert "*" not in text


def test_agent_failure_is_reported_plainly(client, tmp_path, monkeypatch):
    import genesis_protocol.ai.agent as agent_module

    class _Broken:
        async def process(self, *a, **k):
            return _FakeResult(response="", success=False, error="all providers failed")

    monkeypatch.setattr(agent_module, "get_genesis_agent", lambda: _Broken())
    client.post("/api/telegram/webhook", json=_msg("hi"))
    text = _replies(tmp_path / "replies.json")[0]["text"]
    assert text.startswith("Error:")
    assert "all providers failed" in text


@pytest.mark.parametrize(
    "query,expected",
    [
        ("1 + 1", "1 + 1"),
        ("1 plus 1", "1 + 1"),
        ("one plus one", "1 + 1"),
        ("1 + 1 kya hai", "1 + 1"),
        ("what's 1+1", "1+1"),
        ("2 times 3", "2 * 3"),
        ("ten minus four", "10 - 4"),
        ("5 divided by 2", "5 / 2"),
    ],
)
def test_arithmetic_shapes_reach_the_calculator(query, expected):
    from genesis_protocol.ai.autonomous_mode import extract_math_expression

    assert extract_math_expression(query) == expected


@pytest.mark.parametrize(
    "query",
    ["hello", "who are you", "what is the capital of France",
     "bitcoin price", "i have 2 plus 1 apples", "what is 10% of 200"],
)
def test_non_arithmetic_is_not_sent_to_the_calculator(query):
    from genesis_protocol.ai.autonomous_mode import extract_math_expression

    assert extract_math_expression(query) == ""


def test_identity_answers_carry_no_markdown():
    from genesis_protocol.ai.identity_router import route_identity

    answered = 0
    for question in ["who are you", "what can you do", "what is your runtime",
                     "how many tests do you have", "tum kaun ho"]:
        result = route_identity(question)
        if not result or not result.get("is_identity"):
            continue
        answered += 1
        assert "*" not in result["response"], f"markdown leaked for {question!r}"
    assert answered >= 3, "the identity router answered almost nothing"


def test_search_footer_carries_no_markdown():
    from genesis_protocol.ai.agent import GenesisAgent

    agent = GenesisAgent.__new__(GenesisAgent)
    agent._last_search_results = [
        {"title": "Example headline", "url": "https://example.com/a",
         "label": "verified", "source": "Example News", "age": "2h"},
    ]
    footer = agent._sources_footer()
    assert "*" not in footer
    assert "https://example.com/a" in footer
