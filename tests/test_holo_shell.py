"""Holo 2050 phase 1 — the shared shell and the Control Room home.

The phase 0 audit (docs/holo-2050) set two rules: every panel carries exactly
one of the five honest states, and the core/sangh/shell canvas is a schematic,
not telemetry. These tests pin those rules and the fact that the shell is
actually shared (loaded by the base layout) rather than a one-off page.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "web" / "templates"
STATIC = ROOT / "web" / "static"

HOME = TEMPLATES / "control_room_home.html"
BASE = TEMPLATES / "base_v4.html"
CSS = STATIC / "css" / "holo.css"
JS = STATIC / "js" / "holo-core.js"

STATES = ("live", "verified", "owner", "unavailable", "error")


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as appmod

    monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
    monkeypatch.setenv("GLUTEN_RESEARCH_LEDGER", str(tmp_path / "ledger.jsonl"))
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as c:
        with c.session_transaction() as sess:
            sess["user_id"] = 1
            sess["role"] = "admin"
            sess["username"] = "holo-tester"
        yield c


def test_the_base_shell_loads_the_holo_layer_and_links_the_home(client):
    text = BASE.read_text()
    assert "css/holo.css" in text
    assert "js/holo-core.js" in text
    assert 'href="/dashboard"' in text
    assert ">Command<" in text

    # the layer is part of every routed page, not only the new home
    html = client.get("/knowledge").data.decode()
    assert "css/holo.css" in html
    assert "js/holo-core.js" in html


def test_control_room_home_renders_with_real_endpoints_and_the_five_states(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    html = resp.data.decode()

    for endpoint in (
        "/api/status",
        "/api/identity",
        "/api/capabilities",
        "/api/version",
        "/api/agents",
        "/api/guardian/status",
    ):
        assert endpoint in html, endpoint

    assert 'class="holo-hero"' in html
    assert "data-holo-core" in html
    assert 'class="holo-panel"' in html
    for state in STATES:
        assert f"is-{state}" in html, state


def test_control_room_home_invents_nothing(client):
    html = client.get("/dashboard").data.decode()

    # every dynamic value starts empty until its endpoint answers
    for ident in ("statusBox", "providerBox", "capabilitiesBox", "versionBox",
                  "agentsBox", "guardianBox"):
        assert re.search(rf'id="{ident}"[^>]*><div class="holo-empty">', html), ident

    # the schematic is labelled, never presented as live telemetry
    assert "Not live telemetry" in html
    assert "Schematic" in html

    # no hardcoded counts: the state badges start unavailable
    for ident in ("stateStatus", "stateProviders", "stateCapabilities",
                  "stateVersion", "stateAgents", "stateGuardian"):
        assert re.search(rf'id="{ident}">unavailable<', html), ident


def test_holo_css_defines_the_tokens_the_five_states_and_reduced_motion():
    css = CSS.read_text()
    for token in ("--gx-core", "--gx-live", "--gx-warn", "--gx-alert", "--gx-ok",
                  "--gx-void", "--gx-chamfer"):
        assert token in css, token
    for state in STATES:
        assert f".holo-state.is-{state}" in css, state
    assert ".holo-panel" in css
    assert "prefers-reduced-motion" in css


def test_holo_core_is_a_schematic_that_respects_the_device():
    js = JS.read_text()
    assert "data-holo-core" in js
    assert "document.hidden" in js, "the loop must stop in a hidden tab"
    assert "prefers-reduced-motion" in js
    assert "fetch(" not in js, "the schematic must not read an endpoint as telemetry"
