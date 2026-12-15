"""Per-view identity and motion.

Each view names a scene and says, in plain language, what the view is for. The
decorative renderers that used to draw those scenes (holo.js, alien.js, the
holo-data binder) were removed with the seven-layer stylesheet stack, so the
scene name now only distinguishes views in the markup and the hero partial binds
it to a real endpoint.

What survives from the old motion contract, and is tested here:

- motion is CSS-only, so a page works with JS disabled;
- every animation is disabled under ``prefers-reduced-motion``;
- a view's script never looks up an id its markup does not contain (that throws
  before the first fetch and leaves the page permanently empty).
"""

import re
from pathlib import Path

import pytest

from web.app import app

TEMPLATES = Path(__file__).parent.parent / "web" / "templates"
STATIC = Path(__file__).parent.parent / "web" / "static"
CSS = STATIC / "css" / "genesis-ui.css"
VIEWS_CSS = STATIC / "css" / "views.css"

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


def _scene_for(name):
    match = re.search(r"holo_scene = '([\w-]+)'", (TEMPLATES / name).read_text())
    return match.group(1) if match else None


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


def test_motion_is_css_only_and_degradable():
    for sheet in (CSS, VIEWS_CSS):
        text = sheet.read_text()
        assert "prefers-reduced-motion: reduce" in text, sheet.name
        reduced = text.split("prefers-reduced-motion: reduce")[-1]
        assert "animation" in reduced or "transition" in reduced, (
            f"{sheet.name} declares a reduced-motion block that does nothing")


def test_base_ships_no_decoration_layer():
    base = (TEMPLATES / "base_v4.html").read_text()
    for asset in ("holo.js", "alien.js", "holo-data.js", "stitch.js", "holo-core.js"):
        assert asset not in base, f"{asset} must not come back"
    assert "<canvas" not in base, "the shell no longer paints a background canvas"
    assert "js/nav-search.js" in base


def test_scripts_only_reference_mount_points_that_exist():
    """A view whose script looks up an id that is not in its markup throws
    before it fetches, which leaves the page permanently empty."""
    for name in PAGES.values():
        source = (TEMPLATES / name).read_text()
        ids = set(re.findall(r'id="([\w-]+)"', source))
        used = set(re.findall(r"getElementById\('([\w-]+)'\)", source))
        missing = used - ids
        assert not missing, f"{name} scripts reference missing ids: {sorted(missing)}"
