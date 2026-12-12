"""The seven specialist roles: catalog, routing and owner-gated registration.

Covers the contract:

* every role is a binding over an existing subsystem, not a new engine
* no role holds a tool that runs a binary, writes the tree or needs a credential
* every granted tool exists in the canonical tool registry
* routing is deterministic, refuses a privileged operation, and guesses nothing
* registration requires owner approval, skips what exists, and never widens a
  child's grant past its parent
* the catalog exposes no method that grants, escalates or marks trust

Hermetic: in-memory identity registry, credential store and audit log.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from genesis_protocol.agentic.audit import AuditLog  # noqa: E402
from genesis_protocol.agentic.credentials import CredentialStore  # noqa: E402
from genesis_protocol.agentic.identity_registry import IdentityError, IdentityRegistry  # noqa: E402
from genesis_protocol.roles import (  # noqa: E402
    FORBIDDEN_ROLE_TOOLS,
    ROLES,
    RoleCatalog,
    RoleError,
    get_role,
    role_ids,
    route,
)
from genesis_protocol.roles.catalog import forbidden_grants, unknown_grants  # noqa: E402


@pytest.fixture()
def catalog():
    audit = AuditLog(":memory:")
    ids = IdentityRegistry(path=":memory:", credentials=CredentialStore(":memory:"), audit=audit)
    return RoleCatalog(identities=ids)


def _canonical_tools():
    from genesis_protocol.tools.tool_registry import ToolRegistry

    return sorted(t.name for t in ToolRegistry().get_all_tools())


# -- the catalog --------------------------------------------------------------


def test_eight_roles_with_stable_ids():
    assert role_ids() == [
        "research",
        "security",
        "recovery",
        "data",
        "verify",
        "interface",
        "optimize",
        "simulate",
    ]
    assert len(ROLES) == 8
    assert len({role.display_name for role in ROLES}) == 8


def test_pandora_is_a_sandboxed_simulator_not_an_executor():
    role = get_role("simulate")
    assert role.display_name == "Pandora"
    assert set(role.tools) <= {"calculator", "json"}
    assert any("sandbox" in module for module in role.backs)
    assert any("simulat" in line for line in role.never)


def test_every_role_names_a_real_subsystem():
    import importlib.util

    for role in ROLES:
        assert role.backs, f"{role.role_id} names no subsystem"
        for module in role.backs:
            assert importlib.util.find_spec(module) is not None, f"{role.role_id}: {module}"


def test_every_granted_tool_exists_in_the_canonical_registry():
    assert unknown_grants(_canonical_tools()) == {}


def test_no_role_holds_a_privileged_tool():
    assert forbidden_grants() == {}
    for role in ROLES:
        assert not (set(role.tools) & FORBIDDEN_ROLE_TOOLS), role.role_id
    # The specific capabilities a role must never reach, by name.
    for tool in ("docker", "subprocess", "python", "file_write", "git", "gh", "http"):
        assert tool in FORBIDDEN_ROLE_TOOLS


def test_every_role_states_what_it_never_does():
    for role in ROLES:
        assert role.never, f"{role.role_id} does not say what it refuses"
        assert role.purpose.strip()


def test_a_role_label_is_not_a_permission():
    # The display name is owner-facing only; the identifier drives everything.
    role = get_role("security")
    assert role.display_name == "Satella"
    assert role.role_id == "security"
    with pytest.raises(KeyError):
        get_role("Satella")


# -- routing ------------------------------------------------------------------


@pytest.mark.parametrize(
    "task,expected",
    [
        ("latest news about AI", "research"),
        ("khabar kya hai", "research"),
        ("is the server secure", "security"),
        ("restore the backup", "recovery"),
        ("analyse this csv", "data"),
        ("verify this patch", "verify"),
        ("hello", "interface"),
        ("kitna kharcha hua", "optimize"),
    ],
)
def test_routing_picks_the_role_the_task_belongs_to(task, expected):
    result = route(task)
    assert result.role_id == expected
    assert result.confidence > 0
    assert result.matched


def test_routing_is_deterministic():
    first = route("restore the backup").to_dict()
    for _ in range(5):
        assert route("restore the backup").to_dict() == first


def test_routing_refuses_a_privileged_operation():
    for task in ("deploy the app", "merge the pull request", "rotate the secret"):
        result = route(task)
        assert result.role_id is None
        assert result.refused is True
        assert "owner" in result.reason


def test_routing_does_not_guess():
    for task in ("", "   ", "banana", "purple elephant", "12345"):
        result = route(task)
        assert result.role_id is None
        assert result.refused is False


def test_routing_never_reports_certainty():
    # A keyword match is not understanding, so confidence stays below 1.
    for role in ROLES:
        result = route(" ".join(role.accepts))
        assert result.role_id == role.role_id
        assert result.confidence < 1.0


# -- registration -------------------------------------------------------------


def test_registration_requires_owner_approval(catalog):
    with pytest.raises(RoleError):
        catalog.seed(owner_approved=False)
    assert catalog.identities.list_agents() == []


def test_registration_creates_one_identity_per_role(catalog):
    result = catalog.seed(owner_approved=True, owner_id=1)
    assert result["count"] == 8
    assert result["skipped"] == []
    roles = {agent.role for agent in catalog.identities.list_agents()}
    assert roles == set(role_ids())


def test_registration_is_idempotent_and_never_regrants(catalog):
    catalog.seed(owner_approved=True, owner_id=1)
    before = {a.role: a.tools for a in catalog.identities.list_agents()}
    again = catalog.seed(owner_approved=True, owner_id=1)
    assert again["count"] == 0
    assert sorted(again["skipped"]) == sorted(role_ids())
    after = {a.role: a.tools for a in catalog.identities.list_agents()}
    assert after == before


def test_a_role_cannot_exceed_its_parent(catalog):
    parent = catalog.identities.register(
        name="root",
        role="interface",
        owner_id=1,
        tools=["memory_search"],
        owner_approved=True,
    )
    # `research` needs web_search, which the parent does not hold.
    with pytest.raises(IdentityError):
        catalog.seed(owner_approved=True, owner_id=1, parent_id=parent.agent_id)
    assert len(catalog.identities.list_agents()) == 1


def test_a_role_can_be_seeded_under_a_sufficient_parent(catalog):
    parent = catalog.identities.register(
        name="root",
        role="root",
        owner_id=1,
        tools=sorted({tool for role in ROLES for tool in role.tools}),
        owner_approved=True,
    )
    result = catalog.seed(owner_approved=True, owner_id=1, parent_id=parent.agent_id)
    assert result["count"] == 8
    for agent in catalog.identities.list_agents():
        if agent.agent_id == parent.agent_id:
            continue
        assert set(agent.tools) <= set(parent.tools)


# -- reporting ----------------------------------------------------------------


def test_status_is_read_only_and_reports_the_truth(catalog):
    status = catalog.status()
    assert status["read_only"] is True
    assert status["count"] == 8
    assert status["registered"] == 0
    assert status["available"] == 8
    assert status["unknown_grants"] == {}
    assert status["forbidden_grants"] == {}

    catalog.seed(owner_approved=True, owner_id=1)
    assert catalog.status()["registered"] == 8


def test_describe_reports_a_missing_tool_rather_than_hiding_it():
    partial = RoleCatalog(identities=IdentityRegistry(path=":memory:"), tool_names=["web_search"])
    described = partial.describe("research")
    assert "tavily" in described["tools_missing"]
    assert described["tools_resolved"] == ["web_search"]


def test_describe_unknown_role_returns_none(catalog):
    assert catalog.describe("pandora") is None


def test_the_catalog_cannot_grant_or_escalate(catalog):
    for name in ("grant", "escalate", "set_tools", "approve", "trust"):
        assert not hasattr(catalog, name), name


# -- the web surface ----------------------------------------------------------


@pytest.fixture
def client():
    from web.app import app

    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_api_roles_requires_a_login(client):
    r = client.get("/api/roles")
    assert r.status_code == 401
    assert "error" in r.get_json()


def test_api_roles_reports_the_catalog(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
    r = client.get("/api/roles")
    assert r.status_code == 200
    body = r.get_json()
    assert body["count"] == 8
    ids = [role["role_id"] for role in body["roles"]]
    assert ids == role_ids()
    for role in body["roles"]:
        assert "never" in role and role["never"]
        assert "available" in role


def test_api_roles_can_preview_a_routing(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
    r = client.get("/api/roles?task=restore the backup")
    assert r.status_code == 200
    routing = r.get_json()["routing"]
    assert routing["role_id"] == "recovery"
    assert routing["refused"] is False


def test_api_roles_refuses_a_privileged_task(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
    r = client.get("/api/roles?task=deploy the app")
    routing = r.get_json()["routing"]
    assert routing["role_id"] is None
    assert routing["refused"] is True


# -- the tree: GLUTEN as the root ---------------------------------------------


def test_seed_tree_requires_owner_approval(catalog):
    with pytest.raises(RoleError):
        catalog.seed_tree(owner_approved=False)
    assert catalog.identities.list_agents() == []


def test_seed_tree_registers_gluten_and_seven_children(catalog):
    result = catalog.seed_tree(owner_approved=True, owner_id=1)
    assert result["root_created"] is True
    assert result["count"] == 9
    tree = catalog.tree()
    assert tree["root"]["registered"] is True
    assert tree["root"]["name"] == "gluten"
    assert tree["agents"] == 9
    assert sorted(tree["children"]) == sorted(role_ids())

    root = catalog.identities.get(result["root"])
    assert root.role == "gluten"
    for agent in catalog.identities.list_agents():
        if agent.agent_id == root.agent_id:
            assert agent.parent_id is None
        else:
            assert agent.parent_id == root.agent_id


def test_every_child_grant_is_a_subset_of_the_root(catalog):
    catalog.seed_tree(owner_approved=True, owner_id=1)
    root = catalog.root_identity()
    for agent in catalog.identities.list_agents():
        if agent.agent_id == root.agent_id:
            continue
        assert set(agent.tools) <= set(root.tools), agent.role


def test_seed_tree_is_idempotent(catalog):
    first = catalog.seed_tree(owner_approved=True, owner_id=1)
    second = catalog.seed_tree(owner_approved=True, owner_id=1)
    assert second["root"] == first["root"]
    assert second["root_created"] is False
    assert second["count"] == 0
    assert len(catalog.identities.list_agents()) == 9


def test_tree_reports_zero_when_nothing_is_registered(catalog):
    tree = catalog.tree()
    assert tree["agents"] == 0
    assert tree["root"]["registered"] is False
    assert tree["root"]["agent_id"] is None


# -- the boot gate ------------------------------------------------------------


@pytest.mark.parametrize("value,expected", [("1", True), ("true", True), ("YES", True),
                                            ("on", True), ("0", False), ("", False),
                                            (None, False), ("maybe", False)])
def test_roles_enabled_parses_the_flag(monkeypatch, value, expected):
    from genesis_protocol.roles.bootstrap import roles_enabled

    if value is None:
        monkeypatch.delenv("GLUTEN_ROLES_ENABLED", raising=False)
    else:
        monkeypatch.setenv("GLUTEN_ROLES_ENABLED", value)
    assert roles_enabled() is expected


def test_boot_seed_does_nothing_without_the_flag(monkeypatch, catalog):
    from genesis_protocol.roles import bootstrap

    monkeypatch.delenv("GLUTEN_ROLES_ENABLED", raising=False)
    monkeypatch.setattr("genesis_protocol.roles.get_role_catalog", lambda: catalog)
    result = bootstrap.maybe_seed_roles()
    assert result == {"enabled": False, "seeded": False}
    assert catalog.identities.list_agents() == []


def test_boot_seed_registers_the_tree_when_enabled(monkeypatch, catalog):
    from genesis_protocol.roles import bootstrap

    monkeypatch.setenv("GLUTEN_ROLES_ENABLED", "1")
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "7")
    monkeypatch.setattr("genesis_protocol.roles.get_role_catalog", lambda: catalog)
    result = bootstrap.maybe_seed_roles()
    assert result["enabled"] is True and result["seeded"] is True
    assert result["count"] == 9
    assert all(a.owner_id == 7 for a in catalog.identities.list_agents())


def test_boot_seed_never_raises(monkeypatch):
    from genesis_protocol.roles import bootstrap

    def boom():
        raise RuntimeError("registry unavailable")

    monkeypatch.setenv("GLUTEN_ROLES_ENABLED", "1")
    monkeypatch.setattr("genesis_protocol.roles.get_role_catalog", boom)
    result = bootstrap.maybe_seed_roles()
    assert result["enabled"] is True
    assert result["seeded"] is False
    assert "RuntimeError" in result["error"]


# -- the page -----------------------------------------------------------------


def test_api_roles_reports_the_tree(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
    tree = client.get("/api/roles").get_json()["tree"]
    assert tree["root"]["name"] == "gluten"
    assert isinstance(tree["children"], list)
    assert "agents" in tree


def test_roles_page_requires_a_login(client):
    r = client.get("/roles")
    assert r.status_code == 302
    assert "/login" in r.headers["Location"]


def test_roles_page_reads_the_api_and_hardcodes_no_names(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
    html = client.get("/roles").get_data(as_text=True)
    assert "/api/roles" in html
    # The names come from the API; a hardcoded label would drift from the catalog.
    for role in ROLES:
        assert role.display_name not in html


# -- duties: one real measurement per role ------------------------------------


def test_every_role_has_a_duty():
    from genesis_protocol.roles.duties import DUTIES, duty_for

    assert {d.role_id for d in DUTIES} == set(role_ids())
    for role_id in role_ids():
        duty = duty_for(role_id)
        assert duty is not None
        assert duty.name and duty.detail


def test_duties_are_not_a_background_scheduler():
    # The repo promises no timer-driven autonomy; a duty runs only when asked.
    from genesis_protocol.roles import duties

    source = open(duties.__file__, encoding="utf-8").read()
    for forbidden in ("threading.Thread", "asyncio.create_task", "sched.scheduler",
                      "while True", "APScheduler"):
        assert forbidden not in source


def test_pulse_runs_every_duty_in_catalog_order():
    from genesis_protocol.roles.duties import pulse

    results = pulse()
    assert [r["role_id"] for r in results] == role_ids()
    for result in results:
        assert result["status"] in {"ok", "degraded", "missing", "error"}
        assert result["detail"]
        assert isinstance(result["duration_ms"], int)


def test_a_duty_reports_missing_rather_than_inventing(monkeypatch):
    from genesis_protocol.roles import duties

    monkeypatch.delenv("GENESIS_BACKUP_KEY", raising=False)
    result = duties.duty_for("recovery").run()
    assert result["status"] == "missing"
    assert result["ok"] is None
    assert "GENESIS_BACKUP_KEY" in result["detail"]


def test_a_broken_duty_is_an_error_not_a_crash(monkeypatch):
    from genesis_protocol.roles import duties

    def boom():
        raise RuntimeError("probe exploded")

    duty = duties.Duty("research", "broken", "broken on purpose", boom)
    result = duty.run()
    assert result["status"] == "error"
    assert "RuntimeError" in result["detail"]


def test_pulse_for_one_role_returns_only_that_role():
    from genesis_protocol.roles.duties import pulse

    results = pulse("security")
    assert len(results) == 1
    assert results[0]["role_id"] == "security"
    assert pulse("pandora") == []


def test_api_roles_pulse_requires_a_login(client):
    assert client.get("/api/roles/pulse").status_code == 401


def test_api_roles_pulse_reports_every_role(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
    body = client.get("/api/roles/pulse").get_json()
    assert body["count"] == 8
    assert {r["role_id"] for r in body["pulse"]} == set(role_ids())


def test_api_roles_pulse_404s_on_an_unknown_role(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
    assert client.get("/api/roles/pulse?role=pandora").status_code == 404


# -- the chat path ------------------------------------------------------------


def test_chat_role_routes_a_question_without_a_model():
    from genesis_protocol.roles.integration import chat_role

    routed = chat_role("latest news about AI regulation")
    assert routed["role_id"] == "research"
    assert routed["display_name"] == "Echidna"
    assert "web_search" in routed["tools"]
    assert routed["refused"] is False


def test_chat_role_reports_a_privileged_request_as_refused():
    from genesis_protocol.roles.integration import chat_role

    routed = chat_role("deploy the app to production")
    assert routed["refused"] is True
    assert "privileged" in routed["reason"]


def test_a_role_is_named_only_when_its_own_tool_ran():
    from genesis_protocol.roles.integration import chat_role, role_footer

    routed = chat_role("latest news about AI regulation")
    assert "Echidna" in role_footer(routed, ["web_search"])
    # The tool that ran is not this role's, so the role is not claimed.
    assert role_footer(routed, ["calculator"]) == ""
    assert role_footer(routed, []) == ""


def test_a_refusal_is_stated_even_when_no_tool_ran():
    from genesis_protocol.roles.integration import chat_role, role_footer

    footer = role_footer(chat_role("merge the pull request"), [])
    assert "refused" in footer.lower()
    assert "owner" in footer.lower()


def test_an_unrouted_question_gets_no_footer():
    from genesis_protocol.roles.integration import chat_role, role_footer

    routed = chat_role("zzz qqq")
    assert routed["role_id"] is None
    assert role_footer(routed, ["web_search"]) == ""
    assert role_footer(None, ["web_search"]) == ""


def test_agent_response_carries_the_routed_role():
    from genesis_protocol.ai.agent import AgentResponse

    assert AgentResponse(success=True, response="x", mode="normal").role_id is None
    assert AgentResponse(success=True, response="x", mode="normal", role_id="research").role_id == "research"


def test_role_ran_is_false_when_the_role_did_nothing():
    from genesis_protocol.roles.integration import chat_role, role_ran

    routed = chat_role("restore the backup")
    assert routed["role_id"] == "recovery"
    # Routed, but no recovery tool ran: the JSON must not imply it did work.
    assert role_ran(routed, []) is False
    assert role_ran(routed, ["web_search"]) is False
    assert role_ran(routed, ["grep"]) is True


def test_role_ran_is_false_for_a_refusal():
    from genesis_protocol.roles.integration import chat_role, role_ran

    assert role_ran(chat_role("deploy the app"), ["web_search"]) is False
