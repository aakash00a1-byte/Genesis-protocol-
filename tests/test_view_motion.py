"""Holographic layer: a scene and a plain-language meaning per option.

Each view names its own scene, so no two options look alike, and every scene
the templates ask for must exist in the renderer — a missing scene would leave
a blank hero that looks like a broken page.
"""

import re
from pathlib import Path

import pytest

from web.app import app

TEMPLATES = Path(__file__).parent.parent / "web" / "templates"
STATIC = Path(__file__).parent.parent / "web" / "static"

PAGES = {
    "/models": "models.html",
    "/tools": "tools.html",
    "/agents": "agents.html",
    "/memory": "memory.html",
    "/history": "history.html",
    "/knowledge": "knowledge.html",
    "/capabilities": "capabilities.html",
    "/voice": "voice.html",
    "/files": "files.html",
    "/prompts": "prompts.html",
}


@pytest.fixture
def client():
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess["user_id"] = 1
            sess["username"] = "motion-tester"
            sess["is_admin"] = False
        yield c


def _scenes_defined():
    source = (STATIC / "js" / "holo.js").read_text()
    body = source.split("var scenes = {")[1].split("\n  };\n")[0]
    return set(re.findall(r"^\s{4}(\w+): function", body, re.M))


def _scene_for(name):
    match = re.search(r"holo_scene = '([\w-]+)'", (TEMPLATES / name).read_text())
    return match.group(1) if match else None


def test_renderer_defines_every_scene_a_view_can_ask_for():
    defined = _scenes_defined()
    wanted = {_scene_for(name) for name in PAGES.values()}
    assert wanted <= defined, f"missing scenes: {sorted(wanted - defined)}"


def test_every_view_names_a_scene_and_a_meaning():
    for name in PAGES.values():
        source = (TEMPLATES / name).read_text()
        assert _scene_for(name), f"{name} declares no scene"
        meaning = re.search(r"holo_meaning = '([^']+)'", source)
        assert meaning and len(meaning.group(1)) > 20, f"{name} has no plain-language meaning"


def test_no_two_views_share_a_scene():
    scenes = [_scene_for(name) for name in PAGES.values()]
    assert len(set(scenes)) == len(scenes), f"duplicate scenes: {scenes}"


@pytest.mark.parametrize("path", sorted(PAGES))
def test_page_renders_its_hero(client, path):
    html = client.get(path).data.decode()
    assert 'class="vx-hero"' in html, f"{path} has no hero"
    assert f'data-scene="{_scene_for(PAGES[path])}"' in html
    assert "Matlab" in html, f"{path} does not explain the option"


def test_base_template_ships_transition_and_ripple():
    base = (TEMPLATES / "base_v4.html").read_text()
    assert "js/holo.js" in base
    assert "is-leaving" in base and "is-entering" in base
    assert "vx-ripple" in base
    assert "prefers-reduced-motion" in base


def test_motion_css_is_complete():
    css = (STATIC / "css" / "views.css").read_text()
    for token in ("vx-hero", "vx-page-in", "vx-ripple", "vx-bar"):
        assert token in css, f"{token} missing from views.css"
    reduced = css.split("prefers-reduced-motion: reduce")[-1]
    assert "vx-ripple" in reduced, "ripple must be disabled for reduced motion"


def test_renderer_pauses_when_the_tab_is_hidden():
    js = (STATIC / "js" / "holo.js").read_text()
    assert "document.hidden" in js, "the loop must stop drawing in a hidden tab"
    assert "matchMedia" in js, "the renderer must honour prefers-reduced-motion"


def test_scripts_only_reference_mount_points_that_exist():
    """A view whose script looks up an id that is not in its markup throws
    before it fetches, which leaves the page permanently empty. Catch it here
    instead of in a browser."""
    for name in PAGES.values():
        source = (TEMPLATES / name).read_text()
        ids = set(re.findall(r'id="([\w-]+)"', source))
        used = set(re.findall(r"getElementById\('([\w-]+)'\)", source))
        missing = used - ids
        assert not missing, f"{name} scripts reference missing ids: {sorted(missing)}"


ALIEN_CSS = STATIC / "css" / "alien.css"
ALIEN_JS = STATIC / "js" / "alien.js"


def test_alien_skin_ships_hud_pieces():
    css = ALIEN_CSS.read_text()
    for token in ("#alienSky", ".vx-telemetry", "#alienBoot", "#alienReticle", "alien-scan", "clip-path"):
        assert token in css, f"{token} missing from alien.css"
    assert "prefers-reduced-motion" in css
    reduced = css.split("prefers-reduced-motion: reduce")[-1]
    for token in ("#alienBoot", "#alienReticle"):
        assert token in reduced, f"{token} must be off under reduced motion"


def test_alien_layer_respects_the_device():
    js = ALIEN_JS.read_text()
    assert "(pointer: fine)" in js, "the reticle must never appear on a touch device"
    assert "document.hidden" in js, "the sky must stop drawing in a hidden tab"
    assert "prefers-reduced-motion" in js
    assert "sessionStorage" in js, "the boot sequence must run once per session"


def test_holo_scenes_are_framed_by_hud_chrome():
    js = (STATIC / "js" / "holo.js").read_text()
    assert "function hud(" in js, "scenes need the instrument overlay"
    assert js.count("hud(ctx, box.w, box.h") == 1, "the overlay is drawn once per frame"


def test_base_loads_the_alien_layer(client):
    html = client.get("/models").data.decode()
    assert "css/alien.css" in html
    assert "js/alien.js" in html
    assert 'id="alienSky"' in html
    assert "Orbitron" in html
