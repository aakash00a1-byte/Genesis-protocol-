"""The capability report must degrade honestly, never 500.

`/api/capabilities` and `/api/skills` both build their payload from the skill
registry, and the registry imports optional dependencies at module load. A
missing one (PyYAML was undeclared) raised straight out of the view, so the
Skills screen received a 500 HTML page: no list, no reason, nothing to render.

The report now says what failed. These tests pin that: an unloadable registry
produces a 200 with an empty list and a stated reason, and a healthy registry
still produces the real list.
"""

import pytest

from web.app import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_capabilities_reports_a_registry_failure_instead_of_500(client, monkeypatch):
    import genesis_protocol.skills as skills_pkg

    def boom():
        raise ModuleNotFoundError("No module named 'yaml'")

    monkeypatch.setattr(skills_pkg, "get_skill_registry", boom)

    resp = client.get("/api/capabilities")

    assert resp.status_code == 200, "a broken registry must not become a 500"
    body = resp.get_json()
    assert body["skills"] == []
    assert body["skill_execution"] is False
    assert body["skill_error"], "the report must state that loading failed"
    assert "yaml" not in body["skill_error"], (
        "exception text must not cross the HTTP boundary; it belongs in the log"
    )


def test_capabilities_lists_real_skills_when_the_registry_loads(client):
    pytest.importorskip("yaml")

    resp = client.get("/api/capabilities")

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["skill_error"] is None
    assert body["skill_execution"] is True
    assert len(body["skills"]) > 0
    for skill in body["skills"]:
        assert set(skill) >= {"name", "category", "runnable_tools", "unavailable_tools"}
        overlap = set(skill["runnable_tools"]) & set(skill["unavailable_tools"])
        assert not overlap, "a tool cannot be both runnable and unavailable"


def test_skills_endpoint_answers_json_not_a_redirect(client):
    resp = client.get("/api/skills")

    assert resp.status_code in (200, 401, 403)
    assert resp.is_json, "an /api/ path must answer JSON, never an HTML redirect"
