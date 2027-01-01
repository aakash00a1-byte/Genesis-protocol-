"""Honest live-data behaviour: never fabricate when a tool fails.

Live probing showed GLUTEN inventing news, weather and prices. Two causes:

1. ``_execute_tools`` read ``result.response`` on a ``ToolResult`` that only has
   ``data``. The AttributeError was swallowed, so even a *successful* search was
   discarded and the model answered from nothing.
2. Nothing told the model that a needed tool had failed, so it filled the gap
   with invented facts, sometimes narrating a fake "*searching...*".

These tests pin the fixed contract.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _agent_with_execute_tool(mock):
    """Patch the singleton's tool executor, restoring it afterwards.

    ``get_genesis_agent`` / ``get_tool_system`` return shared singletons, so a
    plain attribute assignment leaks into every later test. ``patch.object``
    undoes the patch on exit.
    """
    from genesis_protocol.ai.agent import get_genesis_agent

    agent = get_genesis_agent()
    return patch.object(agent.tool_system, "execute_tool", new=mock), agent


class TestExecuteToolsReportsOutcome:
    def test_successful_tool_result_is_used(self):
        """A ToolResult carries data; it must be surfaced, not dropped."""
        from genesis_protocol.ai.tool_system import ToolResult

        patcher, agent = _agent_with_execute_tool(
            AsyncMock(return_value=ToolResult(True, data={"answer": "real data"}))
        )
        with patcher:
            text, failures = _run(agent._execute_tools(["web_search"], "any query"))

        assert "real data" in text
        assert failures == []

    def test_failed_tool_is_reported_as_failure(self):
        from genesis_protocol.ai.tool_system import ToolResult

        patcher, agent = _agent_with_execute_tool(
            AsyncMock(return_value=ToolResult(False, error="search failed"))
        )
        with patcher:
            text, failures = _run(agent._execute_tools(["web_search"], "any query"))

        assert failures, "a failed tool must be reported"
        assert "search failed" in failures[0]

    def test_success_without_data_is_a_failure(self):
        from genesis_protocol.ai.tool_system import ToolResult

        patcher, agent = _agent_with_execute_tool(
            AsyncMock(return_value=ToolResult(True, data=None))
        )
        with patcher:
            _, failures = _run(agent._execute_tools(["web_search"], "any query"))

        assert failures

    def test_tool_exception_is_reported(self):
        patcher, agent = _agent_with_execute_tool(AsyncMock(side_effect=RuntimeError("boom")))
        with patcher:
            _, failures = _run(agent._execute_tools(["web_search"], "any query"))

        assert failures and "boom" in failures[0]


class TestLiveDataQueriesRouteToTools:
    @pytest.mark.parametrize("query", [
        "what is the latest news about AI today",
        "what is the weather in Delhi",
        "today's USD to INR exchange rate",
    ])
    def test_live_data_query_triggers_autonomous(self, query):
        """News/weather must reach autonomous mode, where tools run."""
        from genesis_protocol.ai.autonomous_mode import get_mode_manager

        assert get_mode_manager().should_use_autonomous(query) is True

    @pytest.mark.parametrize("query", [
        "what is the latest news about AI today",
    ])
    def test_live_data_query_detects_web_search(self, query):
        from genesis_protocol.ai.agent import get_genesis_agent

        assert "web_search" in get_genesis_agent()._detect_tool_needs(query)

    def test_weather_query_uses_exact_provider_not_search(self):
        """Weather has an exact key-free provider, so it must not go to search."""
        from genesis_protocol.ai.agent import get_genesis_agent

        tools = get_genesis_agent()._detect_tool_needs("what is the weather in Delhi")
        assert "get_weather" in tools
        assert "web_search" not in tools


class TestExactLiveToolsReachTheToolPath:
    """A weather/FX/coin question must call its provider, not the model's memory.

    These tools execute only on the autonomous (tool) path, and the trigger
    list in ``autonomous_mode`` is a separate vocabulary that had drifted
    behind the detector. Live probe on 2027-01-01: "EUR to INR" and "shiba inu
    price" detected the right tool and then answered from NORMAL mode, where no
    tool runs, so the rate or price came from the model's memory instead of
    frankfurter / CoinGecko.
    """

    @pytest.mark.parametrize("query", [
        "USD to INR rate",
        "EUR to INR",
        "GBP to INR",
        "1 USD in INR",
        "convert 100 USD to INR",
        "shiba inu price",
        "cardano price",
        "how much is bnb",
        "weather in Delhi",
    ])
    def test_query_requires_the_live_tool_path(self, query):
        from genesis_protocol.ai.agent import get_genesis_agent

        agent = get_genesis_agent()
        assert agent._detect_tool_needs(query), query
        assert agent._live_tool_path_required(query) is True

    @pytest.mark.parametrize("query", [
        "hi",
        "how are you",
        "write me a poem",
        "what is a database index",
    ])
    def test_ordinary_chat_does_not_require_it(self, query):
        from genesis_protocol.ai.agent import get_genesis_agent

        assert get_genesis_agent()._live_tool_path_required(query) is False

    def test_two_named_currencies_are_a_conversion_request(self):
        """The old guard needed "rate"/"convert"/"currency"/"usd", so a plain
        currency pair was not detected as an FX question at all."""
        from genesis_protocol.ai.agent import get_genesis_agent

        tools = get_genesis_agent()._detect_tool_needs("EUR to INR")
        assert "get_exchange_rate" in tools

    @pytest.mark.parametrize("query", ["EUR to INR", "shiba inu price"])
    def test_process_runs_the_live_tool_path(self, query):
        """The mode decision, not just the detector, has to pick the tool path."""
        from genesis_protocol.ai.agent import AgentResponse, get_genesis_agent

        agent = get_genesis_agent()
        seen = {}

        async def fake_autonomous(*args, **kwargs):
            seen["mode"] = "autonomous"
            return AgentResponse(
                success=True, response="auto", mode="autonomous", model_used="m",
                provider_used="p", quality_score=1.0, planning_active=True,
                tools_used=[], memory_used=False, execution_time_ms=0,
            )

        async def fake_normal(*args, **kwargs):
            seen["mode"] = "normal"
            return AgentResponse(
                success=True, response="normal", mode="normal", model_used="m",
                provider_used="p", quality_score=1.0, planning_active=False,
                tools_used=[], memory_used=False, execution_time_ms=0,
            )

        with patch.object(agent, "_process_autonomous", new=fake_autonomous), \
                patch.object(agent, "_process_normal", new=fake_normal):
            _run(agent.process(query))

        assert seen["mode"] == "autonomous", query


class TestHonestyRuleInPrompt:
    def test_system_prompt_forbids_inventing_live_facts(self):
        from genesis_protocol.ai.agent import get_genesis_agent

        prompt = get_genesis_agent()._get_system_prompt()

        assert "HONESTY RULE" in prompt
        assert "NEVER invent live facts" in prompt
        assert "Tool failure warning" in prompt
