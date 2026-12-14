"""Tests for the read-only skill registry tool exposed to Genesis agents."""

from genesis_protocol.tools.tool_registry import get_tool_registry


def test_skill_registry_tool_is_registered_and_lists_skills():
    tool = get_tool_registry().get_tool("skill_registry")
    assert tool is not None
    result = tool.execute(action="list")
    assert result["success"] is True
    assert result["count"] == len(result["skills"])
    assert result["count"] > 0
    assert all(item.get("skill") for item in result["skills"])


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


def test_skill_search_tool_finds_registered_skills():
    tool = get_tool_registry().get_tool("skill_search")
    assert tool is not None
    result = tool.execute(query="web")
    assert result["success"] is True
    assert result["count"] == len(result["skills"])
    assert any("web" in item["skill"].lower() for item in result["skills"])


def test_skill_health_tool_reports_consistent_counts():
    tool = get_tool_registry().get_tool("skill_health")
    assert tool is not None
    result = tool.execute()
    assert result["success"] is True
    assert result["total_skills"] == result["enabled_skills"] + result["disabled_skills"]
    assert result["total_skills"] == len(result["skills"])
    assert result["runnable_tool_links"] >= 0
    assert result["unavailable_tool_links"] >= 0


def test_skill_validate_tool_checks_registry_without_mutating_it():
    registry = get_tool_registry()
    tool = registry.get_tool("skill_validate")
    assert tool is not None
    before = [(skill.name, skill.enabled) for skill in __import__(
        "genesis_protocol.skills", fromlist=["get_skill_registry"]
    ).get_skill_registry().list_all_skills()]
    result = tool.execute()
    after = [(skill.name, skill.enabled) for skill in __import__(
        "genesis_protocol.skills", fromlist=["get_skill_registry"]
    ).get_skill_registry().list_all_skills()]
    assert result["success"] is True
    assert result["checked"] > 0
    assert result["error_count"] >= 0
    assert result["warning_count"] >= 0
    assert before == after


def test_skill_validate_tool_rejects_unknown_skill():
    tool = get_tool_registry().get_tool("skill_validate")
    result = tool.execute(skill_name="not_a_real_skill")
    assert result["success"] is False
    assert result["valid"] is False


def test_skill_dependency_map_reports_dependencies_and_dependents():
    tool = get_tool_registry().get_tool("skill_dependency_map")
    assert tool is not None
    result = tool.execute()
    assert result["success"] is True
    assert result["count"] == len(result["skills"])
    assert all("dependencies" in item and "dependents" in item for item in result["skills"])


def test_skill_dependency_map_rejects_unknown_skill():
    tool = get_tool_registry().get_tool("skill_dependency_map")
    result = tool.execute(skill_name="not_a_real_skill")
    assert result["success"] is False
