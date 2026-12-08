"""The capability registry must describe what exists, truthfully.

Every claim here is checked against the source it came from: a tool is
`working` only if it says it can run, a route's permission is the decorator
written next to it, and an id is stable so links survive new capabilities.
"""

import pytest

from genesis_protocol.capabilities import registry as cap_registry
from web.app import app


@pytest.fixture(scope="module")
def reg():
    return cap_registry.build_registry()


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


class _FakeTool:
    def __init__(self, name, available=True, permission="safe"):
        self.name = name
        self.description = f"{name} tool"
        self.category = "test"
        self.permission = type("P", (), {"value": permission})()
        self._available = available

    def is_available(self):
        return self._available


class _FakeToolRegistry:
    def __init__(self, tools):
        self._tools = {t.name: t for t in tools}

    def get_all_tools(self):
        return list(self._tools.values())

    def get_tool(self, name):
        return self._tools.get(name)


class _FakeSkill:
    def __init__(self, name, tools):
        self.name = name
        self.category = type("C", (), {"value": "coding"})()
        self.description = f"{name} skill"
        self.tools = tools
        self.version = "1.0.0"


class _FakeSkillRegistry:
    def __init__(self, skills):
        self._skills = skills

    def list_all_skills(self):
        return self._skills


def test_ids_are_unique_and_stable(reg):
    ids = [c.capability_id for c in reg.all()]
    assert len(ids) == len(set(ids))
    assert reg.duplicates == []
    for cap in reg.all():
        assert cap.capability_id.startswith(f"{cap.kind}:")
        assert cap.capability_id.split(":", 1)[1].strip()


def test_every_capability_is_complete(reg):
    for cap in reg.all():
        data = cap.to_dict()
        for field in ("capability_id", "name", "kind", "category", "description",
                      "status", "permission"):
            assert data[field], f"{cap.capability_id} is missing {field}"
        assert cap.kind in {"skill", "tool", "api"}
        assert cap.status in {"working", "unavailable", "experimental", "restricted"}
        assert cap.permission in {"public", "user", "owner", "agent", "safe",
                                  "restricted", "admin"}


def test_tool_status_matches_availability(reg):
    from genesis_protocol.tools.tool_registry import get_tool_registry

    tools = get_tool_registry()
    for cap in reg.all():
        if cap.kind != "tool":
            continue
        tool = tools.get_tool(cap.name)
        assert tool is not None
        assert (cap.status == "working") is bool(tool.is_available()), cap.name


def test_skill_status_follows_the_tools_it_declares():
    registry = _FakeToolRegistry([
        _FakeTool("present", available=True),
        _FakeTool("missing", available=False),
    ])
    skills = _FakeSkillRegistry([
        _FakeSkill("all_present", ["present"]),
        _FakeSkill("some_missing", ["present", "missing"]),
        _FakeSkill("all_missing", ["missing"]),
        _FakeSkill("declares_nothing", []),
    ])

    caps = {c.name: c for c in cap_registry._skill_capabilities(skills, registry)}

    assert caps["all_present"].status == "working"
    assert caps["some_missing"].status == "working"
    assert caps["some_missing"].missing == ["missing"]
    assert caps["all_missing"].status == "unavailable"
    assert caps["declares_nothing"].status == "experimental"


def test_restricted_skill_is_labelled(reg):
    skills = [c for c in reg.all() if c.kind == "skill"]
    assert skills, "expected the real skill registry to contribute capabilities"
    for cap in skills:
        if cap.permission == "restricted":
            assert cap.dependencies, "a restricted skill must name the tools that make it so"


def test_api_permission_comes_from_the_route_decorator(reg):
    def permission_of(path, method="GET"):
        cap = reg.get(f"api:{method} {path}")
        assert cap is not None, f"{path} is missing from the registry"
        return cap.permission

    assert permission_of("/api/health") == "public"
    assert permission_of("/api/admin/stats") == "owner"
    assert permission_of("/api/chat/conversations") == "user"


def test_search_matches_name_description_and_id(reg):
    assert reg.search("calculator"), "a tool named calculator must be searchable"
    assert reg.get("tool:calculator") in reg.search("calculator")
    assert reg.search("tool:calculator") == [reg.get("tool:calculator")]
    assert reg.search("zzz-no-such-capability") == []


def test_filters_combine(reg):
    for cap in reg.search(kind="tool", status="unavailable"):
        assert cap.kind == "tool" and cap.status == "unavailable"
    assert reg.search(kind="skill", status="working")


def test_paging_is_bounded_and_reports_more(reg):
    total = len(reg.all())
    first = reg.page(limit=5)
    assert len(first["items"]) == 5
    assert first["total"] == total
    assert first["has_more"] is True

    capped = reg.page(limit=10_000)
    assert capped["limit"] == 100, "a caller cannot ask for the whole registry at once"

    beyond = reg.page(offset=total + 5, limit=5)
    assert beyond["items"] == []
    assert beyond["has_more"] is False


def test_facets_count_every_capability(reg):
    facets = reg.facets()
    assert sum(facets["kinds"].values()) == len(reg.all())
    assert sum(facets["statuses"].values()) == len(reg.all())


def test_registry_endpoint_answers_json(client):
    resp = client.get("/api/capabilities/registry?limit=3")

    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["items"]) == 3
    assert body["total"] > 3
    assert "kinds" in body["facets"]
    assert body["duplicates"] == []


def test_registry_endpoint_rejects_a_bad_offset(client):
    assert client.get("/api/capabilities/registry?offset=abc").status_code == 400
