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


def test_skill_pack_catalog_lists_instruction_only_packs():
    tool = get_tool_registry().get_tool("skill_pack_catalog")
    assert tool is not None
    result = tool.execute(action="list")
    assert result["success"] is True
    assert result["count"] >= 10
    assert all(pack["status"] == "instruction_only" for pack in result["packs"])
    assert all(pack["execution_ready"] is False for pack in result["packs"])
    assert all(pack["enabled"] is False for pack in result["packs"])


def test_skill_pack_catalog_inspects_and_rejects_unknown_pack():
    tool = get_tool_registry().get_tool("skill_pack_catalog")
    found = tool.execute(action="inspect", skill_name="scientific-research")
    missing = tool.execute(action="inspect", skill_name="not-a-real-pack")
    assert found["success"] is True
    assert found["pack"]["name"] == "scientific-research"
    assert found["pack"]["content_sha256"]
    assert missing["success"] is False


def test_skill_pack_registry_reads_only_valid_pack_metadata(tmp_path):
    from genesis_protocol.skills.agent_skill_packs import SkillPackRegistry

    pack_dir = tmp_path / ".agents" / "skills" / "sample-pack"
    pack_dir.mkdir(parents=True)
    (pack_dir / "SKILL.md").write_text(
        "---\nname: sample-pack\ndescription: >\n  A safe sample pack.\ntriggers:\n  - sample\n---\n# Instructions\n",
        encoding="utf-8",
    )
    packs = SkillPackRegistry(tmp_path).list_packs()
    assert len(packs) == 1
    assert packs[0]["name"] == "sample-pack"
    assert packs[0]["description"] == "A safe sample pack."
    assert packs[0]["triggers"] == ["sample"]
    assert packs[0]["execution_ready"] is False


def test_every_state_class_used_by_the_skills_page_is_defined():
    """A template must not use a class the stylesheet never defines."""
    import re
    from pathlib import Path

    html = Path("web/templates/agents.html").read_text(encoding="utf-8")
    css = Path("web/static/css/views.css").read_text(encoding="utf-8")
    used = set(re.findall(r"vx-(?:dot|tag)--[a-z0-9-]+", html))
    assert used, "expected the skills page to render state classes"
    missing = sorted(cls for cls in used if f".{cls}" not in css)
    assert not missing, f"undefined classes in views.css: {missing}"


def test_the_deployed_image_carries_the_skill_manifests():
    """The catalog reads .agents/skills, so both legs of the deploy must ship it.

    Regression: the manifests reached the Space repo but not the image, and the
    live page reported instruction_pack_count: 0 while these tests passed.
    """
    from pathlib import Path

    assert "COPY .agents/" in Path("Dockerfile.hf").read_text(encoding="utf-8")
    assert ".agents/skills" in Path("scripts/hf_deploy.sh").read_text(encoding="utf-8")


def test_socratic_tutor_pack_is_discovered_but_not_executable():
    tool = get_tool_registry().get_tool("skill_pack_catalog")
    assert tool is not None
    result = tool.execute(action="inspect", skill_name="socratic-tutor")
    assert result["success"] is True
    pack = result["pack"]
    assert pack["name"] == "socratic-tutor"
    assert pack["status"] == "instruction_only"
    assert pack["execution_ready"] is False
    assert pack["enabled"] is False
    assert pack["content_sha256"]
