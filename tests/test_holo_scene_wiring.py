"""The hero scenes must be painted, not left as empty boxes.

The single-system rewrite removed the three scripts that used to draw the
`[data-scene]` canvases and then hid the canvases themselves
(`.vx-hero canvas { display: none }`, `.holo-hero__scene { display: none }`).
Every hero rendered as a hollow frame while the copy still promised a scene, and
nothing failed. These tests pin the wiring so a scene cannot go dark again.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "web/templates"
CSS_DIR = ROOT / "web/static/css"
BASE = TEMPLATES / "base_v4.html"
AUTH_BASE = TEMPLATES / "auth_base.html"
SCENE_JS = ROOT / "web/static/js/holo-scene.js"
CSS = CSS_DIR / "genesis-ui.css"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _scene_names_in_templates() -> set[str]:
    names = set()
    for path in TEMPLATES.glob("*.html"):
        text = _read(path)
        names.update(re.findall(r"set\s+holo_scene\s*=\s*['\"]([\w-]+)['\"]", text))
        names.update(re.findall(r'data-scene\s*=\s*"([\w-]+)"', text))
    return names


def _scene_names_in_renderer() -> set[str]:
    body = _read(SCENE_JS).split("var SCENES = {", 1)[1]
    return set(re.findall(r"^\s{4}([A-Za-z_]\w*):\s*function", body, flags=re.M))


def test_the_shell_loads_the_scene_renderer():
    assert "holo-scene.js" in _read(BASE), "base_v4 no longer loads the scene renderer"


def test_every_scene_a_template_asks_for_exists_in_the_renderer():
    wanted = _scene_names_in_templates()
    assert wanted, "no template declares a scene, so the test is not checking anything"
    missing = sorted(wanted - _scene_names_in_renderer())
    assert not missing, f"templates ask for scenes the renderer does not draw: {missing}"


def test_every_scene_hero_ships_a_canvas():
    offenders = []
    for path in TEMPLATES.glob("*.html"):
        text = _read(path)
        for block in re.findall(r"<section[^>]*data-scene[^>]*>(.*?)</section>", text, flags=re.S):
            if "<canvas" not in block:
                offenders.append(path.name)
        if "data-holo-core" in text and "<canvas" not in text:
            offenders.append(path.name)
    assert not offenders, f"hero scene without a canvas: {sorted(set(offenders))}"


def test_no_stylesheet_hides_a_hero_canvas():
    offenders = []
    for path in CSS_DIR.glob("*.css"):
        text = re.sub(r"/\*.*?\*/", "", _read(path), flags=re.S)
        for selector, body in re.findall(r"([^{}]*\bcanvas\b[^{}]*)\{([^}]*)\}", text):
            if "display:none" in body.replace(" ", ""):
                offenders.append((path.name, selector.strip()))
    assert not offenders, f"a stylesheet hides a canvas the renderer paints: {offenders}"


def test_motion_degrades_under_reduced_motion():
    source = _read(SCENE_JS)
    assert "prefers-reduced-motion" in source
    # The loop must be skipped, not merely slowed.
    assert re.search(r"if \(reduceMotion\.matches\) return;", source)


def test_the_renderer_never_invents_a_live_state():
    """A scene with no data source is decoration, and the chip must say so."""
    source = _read(SCENE_JS)
    assert "if (!url) return;" in source
    assert "unreachable" in source


def test_both_shells_carry_the_decoration_layers():
    for shell in (BASE, AUTH_BASE):
        text = _read(shell)
        assert "gx-aura" in text, f"{shell.name} lost the pointer light"
        assert "gx-grain" in text, f"{shell.name} lost the grain layer"
        assert 'name="view-transition"' in text, f"{shell.name} lost cross-page transitions"


def test_the_reveal_attributes_the_templates_emit_are_actually_read():
    """`data-gx-reveal` and `data-gx-delay` were emitted by the templates and
    read by nothing, so every panel arrived with a stagger that did not exist."""
    source = _read(SCENE_JS)
    assert "data-gx-reveal" in source
    assert "data-gx-delay" in source


def test_reveal_cannot_hide_content_when_the_script_never_runs():
    """The hiding rule must be gated on the attribute the script sets, or a JS
    failure leaves a blank page instead of a plain one."""
    css = _read(CSS)
    assert "html[data-reveal-ready] [data-reveal]" in css
    bare = [line for line in css.splitlines() if line.strip() == "[data-reveal] {"]
    assert not bare, "an ungated [data-reveal] rule would hide content without JS"


def test_the_auth_shell_has_its_own_light():
    assert "auth-halo" in _read(AUTH_BASE)
    assert ".auth-halo" in _read(CSS)
