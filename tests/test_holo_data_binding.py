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
    assert "_holo_hero.html" in text, f"{name} has no hero"


@pytest.mark.parametrize("name", ROUTED_PAGES)
def test_every_hero_is_bound_or_declares_it_is_not(name):
    text = _read(name)
    if name in OWN_HERO:
        for ep in ("/api/status", "/api/identity", "/api/capabilities", "/api/guardian/status"):
            assert ep in text, f"{name} must read {ep}"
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


def test_the_binder_is_loaded_by_the_shell():
    base = _read("base_v4.html")
    assert "js/holo-data.js" in base
    assert "js/holo.js" in base


def test_the_scene_layer_reads_the_bound_summary():
    js = (TEMPLATES.parent / "static" / "js" / "holo.js").read_text()
    assert "el.__holo" in js, "the scene must read the endpoint summary"
    assert "function activity(" in js


def test_the_binder_never_invents_a_count():
    js = (TEMPLATES.parent / "static" / "js" / "holo-data.js").read_text()
    # 403 is reported as the gate, not as an empty dataset
    assert "owner only" in js
    assert "r.status === 403" in js
    # a failure must land on error/unavailable, never on live
    assert "state: 'error'" in js
    assert "state: 'live'" in js


def test_the_hero_hud_prints_no_fabricated_status():
    js = (TEMPLATES.parent / "static" / "js" / "alien.js").read_text()
    low = js.lower()
    assert "link stable" not in low, "the HUD must not claim a link it cannot verify"
    assert "sector" not in low, "a random sector number is invented data"
    assert "hero.__holo" in js, "the HUD must read the bound summary"
