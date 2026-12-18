"""The live-data skills declare tools that resolve, and fail honestly.

These skills exist because a search snippet rarely carries an exact
temperature, rate or price: each one declares the provider that returns the
number, so a skill run either produces the number or says why it could not.

No test here reaches the network. The providers are exercised live by hand;
what is pinned here is the wiring (a declared tool resolves and is safe to
run), the parameter gate (a call with no location is refused before any
request), and the normalisation of a provider failure into ``success: False``
so the runner never reports a failed lookup as a result.
"""

import pytest

from genesis_protocol.skills import get_skill_registry
from genesis_protocol.tools.skill_tools import _live_result, register_skill_tools, tools_for_skill
from genesis_protocol.tools.tool_registry import get_tool_registry

SKILL_TOOL = {
    "live_weather": "weather",
    "live_exchange_rate": "fx",
    "live_crypto_price": "crypto",
}


@pytest.fixture()
def registry():
    reg = get_tool_registry()
    register_skill_tools(reg)
    return reg


@pytest.mark.parametrize("skill_name,tool_name", SKILL_TOOL.items())
def test_live_skill_declares_its_provider(skill_name, tool_name):
    skill = get_skill_registry().get_skill(skill_name)
    assert skill is not None, skill_name
    assert skill.tools == [tool_name]


@pytest.mark.parametrize("skill_name,tool_name", SKILL_TOOL.items())
def test_declared_tool_resolves_and_is_safe(registry, skill_name, tool_name):
    tool = registry.get_tool(tool_name)
    assert tool is not None, f"{tool_name} is not registered"
    assert tool.is_available() is True
    assert tool.permission.value == "safe"
    assert tools_for_skill(skill_name, registry) == [tool_name]


def test_weather_without_a_location_is_refused_before_any_request(registry):
    result = registry.execute("weather", {})
    assert result["success"] is False
    assert "location" in result["error"]


def test_fx_without_both_currencies_is_refused(registry):
    assert registry.execute("fx", {"base": "USD"})["success"] is False
    assert registry.execute("fx", {"quote": "INR"})["success"] is False


def test_provider_error_is_not_reported_as_a_result():
    assert _live_result({"error": "provider HTTP 429"}) == {
        "success": False,
        "error": "provider HTTP 429",
    }
    assert _live_result(None)["success"] is False
    ok = _live_result({"rate": 92.3, "base": "USD", "quote": "INR"})
    assert ok["success"] is True and ok["rate"] == 92.3


def test_skill_runner_reports_a_missing_parameter_as_skipped(registry):
    from genesis_protocol.agentic.skills import SkillRunner

    out = SkillRunner(registry=registry).run(user_id=1, skill_name="live_weather")
    assert out["success"] is False
    assert out["steps"] == [{"tool": "weather", "ran": False, "reason": "no parameters supplied"}]
