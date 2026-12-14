"""Tests for the read-only skill registry tool exposed to Genesis agents."""

from genesis_protocol.tools.tool_registry import get_tool_registry


def test_skill_registry_tool_is_registered_and_lists_skills():
    tool = get_tool_registry().get_tool("skill_registry")
    assert tool is not None
    result = tool.execute(action="list")
    assert result["success"] is True
    assert result["count"] == len(result["skills"])
    assert result["count"] > 0
    assert all("name" not in item or item["name"] for item in result["skills"])


def test_skill_registry_tool_inspects_a_known_skill():
    tool = get_tool_registry().get_tool("skill_registry")
    result = tool.execute(action="inspect", skill_name="web_search")
    assert result["success"] is True
    assert result["skill"]["found"] is True
    assert "declared_tools" in result["skill"]
    assert "runnable_tools" in result["skill"]
    assert "unavailable_tools" in result["skill"]


def test_skill_registry_tool_fails_closed_for_unknown_or_invalid_actions():
    tool = get_tool_registry().get_tool("skill_registry")
    missing = tool.execute(action="inspect", skill_name="not_a_real_skill")
    invalid = tool.execute(action="delete")
    assert missing["success"] is False
    assert "unknown skill" in missing["error"]
    assert invalid["success"] is False
