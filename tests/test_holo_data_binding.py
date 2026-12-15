"""Every page's hologram must be bound to something real, or say it is not.

The rule this file holds: a scene may only be shown as live when an endpoint
backs it. A page with no endpoint keeps its scene but is marked schematic, and
the chip in the hero says so. Decoration must never be readable as activity.
"""
import pathlib
import re

import pytest

TEMPLATES = pathlib.Path(__file__).resolve().parents[1] / "web" / "templates"

# Pages a signed-in user can open. Auth screens and the error page have no
# runtime data to show, so they are deliberately outside this contract.
ROUTED_PAGES = [
    "index_v4.html", "chat.html", "agent_workspace.html", "dashboard.html",
    "control_room_home.html", "settings.html", "admin.html", "infinity.html",
    "roadmap.html", "capabilities.html", "agents.html", "models.html",
    "knowledge.html", "memory.html", "tools.html", "voice.html", "files.html",
    "prompts.html", "history.html",
]

PAGES_WITHOUT_ENDPOINT = {"files.html", "prompts.html", "voice.html"}

# The control room ships its own hero and binds several endpoints directly, so
# it satisfies the contract through its panels rather than the shared partial.
OWN_HERO = {"control_room_home.html"}

# The console has its own head (runtime strip) instead of the shared hero; its
# values come from static/js/control-room.js.
OWN_HEAD = {"chat.html"}


def _read(name):
    path = TEMPLATES / name
    if not path.exists():
        pytest.skip(f"{name} is not part of this tree")
    return path.read_text()


@pytest.mark.parametrize("name", ROUTED_PAGES)
def test_every_page_renders_a_hero(name):
    text = _read(name)
    if name in OWN_HERO:
        assert "canvas" in text and "getJSON('/api/" in text, (
            f"{name} must draw a hero and read real endpoints")
        return
    if name in OWN_HEAD:
        assert 'class="console"' in text, f"{name} must render the console head"
        assert "js/control-room.js" in text, (
            f"{name} binds its strip through control-room.js")
        return
    assert "_holo_hero.html" in text, f"{name} has no hero"


@pytest.mark.parametrize("name", ROUTED_PAGES)
def test_every_hero_is_bound_or_declares_it_is_not(name):
    text = _read(name)
    if name in OWN_HERO:
        for ep in ("/api/status", "/api/identity", "/api/capabilities", "/api/guardian/status"):
            assert ep in text, f"{name} must read {ep}"
        return
    if name in OWN_HEAD:
        js = (TEMPLATES.parent / "static" / "js" / "control-room.js").read_text()
        for ep in ("/api/status", "/api/identity", "/api/capabilities", "/api/version"):
            assert ep in js, f"the console strip must read {ep}"
        return
    if name in PAGES_WITHOUT_ENDPOINT:
        assert "no endpoint serves this page" in text, (
            f"{name} has no endpoint, so it must say so")
        assert "holo_source" not in text, (
            f"{name} must not claim a data source it does not have")
    else:
        assert re.search(r"^\{% set holo_source = '/api/[\w/]+' %\}$", text, re.M), (
            f"{name} must bind its scene to a real endpoint")


def test_the_hero_has_a_state_chip_and_no_default_claim_of_liveness():
    hero = _read("_holo_hero.html")
    assert 'data-holo-state' in hero
    assert "schematic" in hero, "the default chip must not read as live"
    assert "holo_source" in hero


def test_the_shell_binds_its_own_runtime_strip():
    base = _read("base_v4.html")
    # the shell reads health, providers and version; it invents none of them
    for ep in ("/api/health", "/api/identity", "/api/version"):
        assert ep in base, ep
    assert "checking" in base, "values start as checking, never as a claim"


def test_the_console_strip_never_invents_a_value():
    js = (TEMPLATES.parent / "static" / "js" / "control-room.js").read_text()
    # a failed read is reported as unavailable/unknown, never as healthy
    assert "UNAVAILABLE" in js
    assert "UNKNOWN" in js
    # no provider or model name is hardcoded
    for name in ("groq", "gemini", "openai", "claude"):
        assert name not in js.lower(), f"hardcoded provider name: {name}"


def test_no_hero_script_fabricates_status():
    """The decorative HUD layers are gone; the rule they broke must stay broken:
    a page may not print a status it did not read."""
    templates = "\n".join(p.read_text() for p in TEMPLATES.glob("*.html"))
    for claim in ("LINK STABLE", "SIGNAL LOCKED", "ALL SYSTEMS NOMINAL"):
        assert claim not in templates.upper(), f"fabricated status: {claim}"
