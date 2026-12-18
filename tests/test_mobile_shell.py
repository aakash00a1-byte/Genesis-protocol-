"""The phone shell: navigation at the thumb, a compact hero, a reachable composer.

A phone is the main way this is opened. It used to get the desktop layout: a
hamburger drawer for navigation and a hero whose prose plus decorative canvas
filled the whole first screen, so the page's own content started below the fold
and the voice console's Talk button was never visible without scrolling.

These tests pin the structure, not the pixel values, so it cannot drift back.
"""

import json
import re
from pathlib import Path

from web.app import app

ROOT = Path(__file__).parent.parent
BASE = (ROOT / "web" / "templates" / "base_v4.html").read_text()
UI = (ROOT / "web" / "static" / "css" / "genesis-ui.css").read_text()
VIEWS = (ROOT / "web" / "static" / "css" / "views.css").read_text()
VOICE = (ROOT / "web" / "templates" / "voice.html").read_text()
MANIFEST = json.loads((ROOT / "web" / "static" / "manifest.webmanifest").read_text())

TAB_HREFS = ("/dashboard", "/chat", "/voice", "/history")


def _norm(css: str) -> str:
    return " ".join(css.split())


def _media_blocks(css: str, query: str) -> str:
    """Every block whose media query matches `query`, concatenated."""
    out, idx = [], 0
    while True:
        start = css.find(query, idx)
        if start == -1:
            return _norm("\n".join(out))
        open_brace = css.find("{", start)
        depth, i = 0, open_brace
        while i < len(css):
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        out.append(css[open_brace + 1:i])
        idx = i


def _routes() -> set:
    return {str(r) for r in app.url_map.iter_rules()}


def test_tabbar_offers_the_four_primary_pages_plus_a_more_toggle():
    assert 'class="gx-tabbar"' in BASE
    for href in TAB_HREFS:
        assert f'href="{href}" class="gx-tab ' in BASE, href
    more = BASE.split('class="gx-tabbar"', 1)[1].split("</nav>", 1)[0]
    assert "data-gx-rail-toggle" in more, "the More tab must open the drawer"


def test_every_tab_points_at_a_registered_route():
    routes = _routes()
    for href in TAB_HREFS:
        assert href in routes, f"{href} is in the tab bar but not a route"


def test_tabbar_is_hidden_on_desktop_and_shown_on_a_phone():
    assert _norm(".gx-tabbar { display: none; }") in _norm(UI)
    tablet = _media_blocks(UI, "@media (max-width: 1024px)")
    assert ".gx-tabbar {" in tablet
    assert "display: grid" in tablet
    assert "position: fixed" in tablet
    assert "env(safe-area-inset-bottom" in tablet, "must clear the home indicator"
    assert "z-index: 40" in tablet, "the drawer scrim (35) has to stay under it"


def test_content_clears_the_tabbar():
    tablet = _media_blocks(UI, "@media (max-width: 1024px)")
    assert ".gx-content { padding-bottom: calc(88px + env(safe-area-inset-bottom" in tablet


def test_viewport_allows_safe_area_insets():
    assert "viewport-fit=cover" in BASE


def test_rail_toggle_wires_every_button_not_just_the_first():
    # A single querySelector would leave the tab bar's "More" dead.
    assert "querySelectorAll('[data-gx-rail-toggle]')" in BASE
    assert "toggles.forEach" in BASE


def test_heroes_cap_their_scene_on_a_phone_instead_of_hiding_it():
    # Three templates render a hero; each one stacked its scene under the text.
    # The scene is capped, not hidden - test_holo_scene_wiring forbids hiding a
    # canvas the renderer paints, and rightly so.
    phone = _media_blocks(UI, "@media (max-width: 720px)")
    assert ".holo-hero, .gx-hero {" in phone
    assert ".holo-hero__scene, .gx-hero__media {" in phone
    assert "height: 110px" in phone
    assert "-webkit-line-clamp: 2" in phone, "context is clamped, not removed"

    view_phone = _media_blocks(VIEWS, "@media (max-width: 720px)")
    assert ".vx-hero canvas { grid-column: 1; grid-row: 2; height: 110px" in view_phone
    assert "-webkit-line-clamp: 2" in view_phone


def test_phone_controls_are_fingertip_sized_and_fields_do_not_zoom():
    phone = _media_blocks(UI, "@media (max-width: 720px)")
    assert "input, select, textarea { font-size: 16px; }" in phone
    assert "min-height: 44px" in phone


def test_chat_composer_stays_above_the_tabbar():
    tablet = _media_blocks(UI, "@media (max-width: 1024px)")
    assert ".composer { position: sticky" in tablet
    assert "bottom: calc(65px + env(safe-area-inset-bottom" in tablet


def test_voice_console_keeps_talk_reachable():
    phone = _media_blocks(VOICE, "@media (max-width: 860px)")
    assert ".vz-mic { width: 100%" in phone
    assert "position: sticky" in phone
    assert ".vz-controls {" in phone


def test_manifest_is_installable_and_its_shortcuts_are_real_routes():
    assert MANIFEST["display"] == "standalone"
    assert MANIFEST["start_url"] == "/"
    icons = {i["sizes"]: i["src"] for i in MANIFEST["icons"]}
    assert "192x192" in icons and "512x512" in icons
    for src in icons.values():
        assert (ROOT / "web" / src.lstrip("/")).is_file(), f"missing icon {src}"
    routes = _routes()
    for shortcut in MANIFEST.get("shortcuts", []):
        assert shortcut["url"] in routes, shortcut["url"]


def test_no_template_reintroduces_a_fixed_small_base_size():
    # The scale comes from one fluid token on body; a fixed small size here is
    # how the whole app ended up reading as fine print.
    match = re.search(r"body\s*\{[^}]*font-size:\s*clamp\(", UI)
    assert match, "the base size must stay fluid"
