"""The AI Sangh's web surface: real roster, real history, no invented authority.

The Sangh library existed and was tested, but nothing could reach it: no route,
no command. These tests hold the wiring, and the honesty of what it reports.
"""
from __future__ import annotations

import pytest

from web.app import app


@pytest.fixture
def client():
    test_client = app.test_client()
    with test_client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "t"
        # Deliberations and the deliberation record are internal: they expose
        # research discussion and spend provider credit, so both are owner-only.
        sess["role"] = "admin"
    return test_client


@pytest.fixture(autouse=True)
def fresh_sangh(tmp_path, monkeypatch):
    from genesis_protocol.sangh import reset_sangh

    monkeypatch.setenv("GLUTEN_SANGH_HISTORY", str(tmp_path / "sangh_history.jsonl"))
    reset_sangh()
    yield
    reset_sangh()


def test_the_sangh_routes_are_registered():
    routes = {str(rule) for rule in app.url_map.iter_rules()}
    for path in ("/api/sangh/status", "/api/sangh/history", "/api/sangh/deliberate"):
        assert path in routes, f"{path} is not registered"


@pytest.mark.parametrize("method,path", [
    ("get", "/api/sangh/status"),
    ("get", "/api/sangh/history"),
    ("post", "/api/sangh/deliberate"),
])
def test_the_sangh_routes_require_login(method, path):
    anonymous = app.test_client()
    resp = getattr(anonymous, method)(path, json={"question": "hi"})
    assert resp.status_code == 401


def test_status_reports_the_roster_from_configuration(client, monkeypatch):
    from genesis_protocol import sangh as sangh_pkg
    from genesis_protocol.agentic import identity

    monkeypatch.setattr(identity, "describe_runtime", lambda: {
        "providers": [
            {"name": "groq", "available": True, "model": "openai/gpt-oss-120b"},
            {"name": "gemini", "available": True, "model": "gemini-2.5-flash"},
            {"name": "openai", "available": False, "model": None,
             "reason": "no credential configured"},
        ]})
    sangh_pkg.reset_sangh()

    resp = client.get("/api/sangh/status")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["providers_configured"] == 2
    ids = {member["id"] for member in data["roster"]["members"]}
    assert ids == {"groq/openai/gpt-oss-120b", "gemini/gemini-2.5-flash"}
    assert data["families"]  # the roster knows which upstreams are distinct
    # The honest limits are stated, not implied.
    assert data["can_merge"] is False
    assert data["can_deploy"] is False
    assert data["can_approve_own_work"] is False
    assert isinstance(data["unavailable_providers"], list)
    assert data["history"]["ok"] is True


def test_a_provider_without_a_model_is_not_a_member(monkeypatch):
    from genesis_protocol.sangh.roster import roster_from_runtime

    members = roster_from_runtime({"providers": [
        {"name": "groq", "available": True, "model": ""},
        {"name": "gemini", "available": True, "model": "gemini-2.5-flash"},
    ]})
    assert [member.id for member in members] == ["gemini/gemini-2.5-flash"]


def test_history_verifies_the_chain(client):
    resp = client.get("/api/sangh/history")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ledger"]["ok"] is True
    assert isinstance(data["entries"], list)


def test_deliberation_without_a_question_is_a_400(client):
    resp = client.post("/api/sangh/deliberate", json={})
    assert resp.status_code == 400
    assert "question required" in resp.get_json()["error"]


def test_deliberation_without_members_is_a_503_that_names_the_reason(client, monkeypatch):
    from genesis_protocol.sangh import roster

    monkeypatch.setattr(roster, "roster_from_runtime", lambda runtime=None: [])
    from genesis_protocol.sangh import reset_sangh

    reset_sangh()

    resp = client.post("/api/sangh/deliberate", json={"question": "what is 2+2?"})
    assert resp.status_code == 503
    data = resp.get_json()
    assert "no AI provider is configured" in data["error"]
    assert isinstance(data["unavailable_providers"], list)


def test_deliberation_records_agreement_without_calling_it_proof(client, monkeypatch):
    from genesis_protocol.ai import council as council_module
    from genesis_protocol.sangh import reset_sangh, roster
    from genesis_protocol.sangh.members import SanghMember

    monkeypatch.setattr(roster, "roster_from_runtime", lambda runtime=None: [
        SanghMember(id="groq/m1", provider="groq", model="m1", capabilities=["answer"]),
        SanghMember(id="gemini/m2", provider="gemini", model="m2", capabilities=["answer"]),
    ])
    reset_sangh()

    class FakeCouncil:
        async def deliberate(self, messages, user_input=None, **kwargs):
            return council_module.CouncilResult(
                success=True,
                strategy=council_module.CouncilStrategy.BEST,
                answer="4",
                members=[
                    council_module.CouncilMember("groq", "m1", content="4", score=0.9),
                    council_module.CouncilMember("gemini", "m2", content="4", score=0.8),
                ],
                consensus=1.0,
            )

    monkeypatch.setattr(council_module, "get_council", lambda: FakeCouncil())

    resp = client.post("/api/sangh/deliberate", json={"question": "what is 2+2?"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "consensus_unverified"
    assert data["evidence_backed"] is False
    assert data["is_proof"] is False
    assert data["owner_required"] is True
    assert data["answer"] == "4"
    assert len(data["analyses"]) == 2
    assert "neither is proof" in data["note"]
    assert "candidate" in data["note"]

    history = client.get(f"/api/sangh/history?task_id={data['task_id']}").get_json()
    kinds = [entry["kind"] for entry in history["entries"]]
    assert kinds.count("analysis") == 2
    assert "resolution" in kinds


def test_disagreement_is_recorded_not_averaged(client, monkeypatch):
    from genesis_protocol.ai import council as council_module
    from genesis_protocol.sangh import reset_sangh, roster
    from genesis_protocol.sangh.members import SanghMember

    monkeypatch.setattr(roster, "roster_from_runtime", lambda runtime=None: [
        SanghMember(id="groq/m1", provider="groq", model="m1", capabilities=["answer"]),
        SanghMember(id="gemini/m2", provider="gemini", model="m2", capabilities=["answer"]),
    ])
    reset_sangh()

    class DisagreeingCouncil:
        async def deliberate(self, messages, user_input=None, **kwargs):
            return council_module.CouncilResult(
                success=True, strategy=council_module.CouncilStrategy.VOTE, answer="4",
                members=[
                    council_module.CouncilMember("groq", "m1", content="the answer is four"),
                    council_module.CouncilMember("gemini", "m2", content="absolutely not"),
                ], consensus=0.0)

    monkeypatch.setattr(council_module, "get_council", lambda: DisagreeingCouncil())

    data = client.post("/api/sangh/deliberate",
                       json={"question": "what is 2+2?"}).get_json()
    assert data["status"] == "unresolved"
    assert data["disagreement"], "the disagreement must be recorded verbatim"
    assert data["evidence_backed"] is False


def test_get_sangh_is_one_instance_per_process():
    from genesis_protocol.sangh import get_sangh, reset_sangh

    assert get_sangh() is get_sangh()
    first = get_sangh()
    reset_sangh()
    assert get_sangh() is not first


def test_the_sangh_offers_no_way_to_approve_itself():
    from genesis_protocol.sangh import get_sangh

    sangh = get_sangh()
    for forbidden in ("merge", "deploy", "push", "approve_own_work", "grant",
                      "escalate", "self_approve"):
        assert not hasattr(sangh, forbidden), (
            f"Sangh.{forbidden} would let the Sangh act as its own authority")
