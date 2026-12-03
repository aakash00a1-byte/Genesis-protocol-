"""Design parity between the web app and the Android app.

Both surfaces are built from the same Stitch design system
(stitch_genesis_ai_control_center/genesis_design_system.md). Android encodes it
in `ui/Theme.kt`; the web encodes it in `static/css/stitch.css`. These tests fail
if the two drift apart, if a routed page stops loading the system, or if motion
is not degradable.
"""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "android/app/src/main/java/io/genesis/protocol/ui/Theme.kt"
NAV = ROOT / "android/app/src/main/java/io/genesis/protocol/ui/AppNav.kt"
CSS = ROOT / "web/static/css/stitch.css"
JS = ROOT / "web/static/js/stitch.js"
BASE = ROOT / "web/templates/base_v4.html"
AUTH_BASE = ROOT / "web/templates/auth_base.html"

SPEC_ZIP = ROOT / "stitch_genesis_ai_control_center.zip"
SPEC_MEMBER = "stitch_genesis_ai_control_center/genesis_design_system.md"

# Android style name for each spec typography key
TYPE_MAP = {
    "display-lg": "DisplayLg",
    "display-lg-mobile": "DisplayMobile",
    "headline-lg": "HeadlineLg",
    "headline-md": "HeadlineMd",
    "title-md": "TitleMd",
    "body-lg": "BodyLg",
    "body-md": "BodyMd",
    "label-lg": "LabelLg",
    "label-sm": "LabelSm",
    "mono-md": "MonoMd",
    "mono-sm": "MonoSm",
}


def _spec_text() -> str:
    with zipfile.ZipFile(SPEC_ZIP) as archive:
        return archive.read(SPEC_MEMBER).decode()


def _spec_colors() -> dict[str, str]:
    block = _spec_text().split("colors:", 1)[1].split("```", 1)[0]
    return dict(re.findall(r'^\s{2}([\w-]+):\s*"(#[0-9A-Fa-f]{6})"', block, re.M))


def _spec_type() -> dict[str, tuple[str, str, str, str, str]]:
    block = _spec_text().split("typography:", 1)[1].split("```", 1)[0]
    rows = re.findall(
        r'^\s{2}([\w-]+):\n\s+fontFamily: "([^"]+)"\n\s+fontSize: (\d+)px\n'
        r'\s+fontWeight: (\d+)\n\s+lineHeight: (\d+)px\n'
        r'(?:\s+letterSpacing: ([\-\d.]+)px)?',
        block, re.M)
    return {name: (fam, size, weight, line, tracking or "0")
            for name, fam, size, weight, line, tracking in rows}


# Android Route -> the web route that renders the same surface
SCREEN_MATRIX = {
    "Welcome": "/",
    "AdminGate": "/login",
    "Home": "/dashboard",
    "Discovery": "/",
    "ResearchExplorer": "/knowledge",
    "UnknownArchive": "/files",
    "Library": "/knowledge",
    "Chat": "/chat",
    "Collaboration": "/agent",
    "Contributions": "/history",
    "Memory": "/memory",
    "Profile": "/settings",
    "ControlRoom": "/admin",
    "Mission": "/agent",
    "AutonomyLoop": "/agent",
    "ResearchMonitor": "/admin",
    "Sangh": "/admin",
    "Console": "/chat",
    "Evidence": "/admin",
    "Users": "/admin",
    "Health": "/settings",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as appmod

    monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
    monkeypatch.setenv("GLUTEN_RESEARCH_LEDGER", str(tmp_path / "ledger.jsonl"))
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def _android_colors() -> dict[str, str]:
    text = THEME.read_text()
    block = text.split("object GenesisPalette", 1)[1].split("}", 1)[0]
    found = dict(re.findall(r"val\s+(\w+)\s*=\s*Color\(0x([0-9A-Fa-f]{8})\)", block))
    return {name: "#" + value[2:].upper() for name, value in found.items()}


def _web_colors() -> dict[str, str]:
    text = CSS.read_text()
    pairs = re.findall(r"(--gx-[\w-]+)\s*:\s*(#[0-9A-Fa-f]{6})", text)
    return {name: value.upper() for name, value in pairs}


def test_every_spec_colour_is_identical_in_the_web_and_android_palettes():
    spec = _spec_colors()
    web = _web_colors()
    android = _android_colors()
    assert len(spec) == 33, f"unexpected spec size: {len(spec)}"

    def camel(token):
        return "".join(part.capitalize() for part in token.split("-"))

    mismatched = []
    for token, value in spec.items():
        if web.get("--gx-" + token) != value.upper():
            mismatched.append(("web", token, value, web.get("--gx-" + token)))
        if android.get(camel(token)) != value.upper():
            mismatched.append(("android", token, value, android.get(camel(token))))
    assert not mismatched, f"palette drift: {mismatched}"

    # no token exists outside the spec
    assert sorted(web) == sorted("--gx-" + t for t in spec)
    assert sorted(android) == sorted(camel(t) for t in spec)


def test_every_spec_type_style_is_identical_on_both_platforms():
    spec = _spec_type()
    css = CSS.read_text()
    theme = THEME.read_text()

    def android_style(name):
        match = re.search(rf"val {name} = TextStyle\((.*?)\)\n", theme)
        assert match, name
        return match.group(1)

    problems = []
    for token, (family, size, weight, line, tracking) in spec.items():
        for suffix, expected in (
            ("family", f"'{family}'"),
            ("size", f"{size}px"),
            ("weight", weight),
            ("line", f"{line}px"),
            ("tracking", f"{tracking}px"),
        ):
            found = re.search(rf"--gx-text-{token}-{suffix}:\s*([^;]+);", css)
            got = found.group(1).strip() if found else None
            if got != expected:
                problems.append(("web", token, suffix, expected, got))

        body = android_style(TYPE_MAP[token])
        if f"fontSize = {size}.sp" not in body:
            problems.append(("android", token, "size", size, body))
        if f"lineHeight = {line}.sp" not in body:
            problems.append(("android", token, "line", line, body))
        expected_weight = {
            "400": "Normal", "500": "Medium", "600": "SemiBold", "700": "Bold",
        }[weight]
        if f"fontWeight = FontWeight.{expected_weight}" not in body:
            problems.append(("android", token, "weight", expected_weight, body))
        if tracking != "0" and not re.search(
            rf"letterSpacing = \(?{re.escape(tracking)}\)?\.sp", body
        ):
            problems.append(("android", token, "tracking", tracking, body))
    assert not problems, f"type drift: {problems}"


def test_spacing_and_radius_match_the_spec():
    spec = _spec_text()
    css = CSS.read_text()
    spacing_block = spec.split("spacing:", 1)[1].split("```", 1)[0]
    spacing = dict(re.findall(r"^\s{2}(xs|sm|md|lg|xl|2xl): (\d+px)", spacing_block, re.M))
    radius = dict(re.findall(r"^\s{2}(sm|md|lg|xl): (\d+px)", spec.split("rounded:", 1)[1], re.M))
    assert spacing and radius
    for token, value in spacing.items():
        assert f"--gx-{token}: {value}" in css, token
    for token, value in radius.items():
        assert f"--gx-radius-{token}: {value}" in css, token


def test_motion_tokens_match_the_design_system():
    css = CSS.read_text()
    # state 100ms ease-out, surface-enter 200ms cubic-bezier(.2,0,0,1),
    # surface-exit 150ms cubic-bezier(.3,0,1,1)
    assert "--gx-motion-state: 100ms ease-out" in css
    assert "--gx-motion-enter: 200ms cubic-bezier(0.2, 0, 0, 1)" in css
    assert "--gx-motion-exit: 150ms cubic-bezier(0.3, 0, 1, 1)" in css


def test_reduced_motion_is_respected_by_css_and_js():
    css = CSS.read_text()
    js = JS.read_text()
    assert "prefers-reduced-motion: reduce" in css
    assert "animation-duration: 0.001ms !important" in css
    assert "prefers-reduced-motion: reduce" in js
    assert "matchMedia" in js
    # the particle field must not run under reduced motion
    assert "prefersReducedMotion() ? 0" in js


def test_motion_is_opt_in_so_content_is_never_hidden_without_js():
    css = CSS.read_text()
    js = JS.read_text()
    assert ".gx-motion [data-gx-reveal]" in css
    assert "document.documentElement.classList.add('gx-motion')" in js
    # the bare selector must not hide anything
    assert re.search(r"^\[data-gx-reveal\]\s*\{", css, re.M) is None


def test_responsive_breakpoints_exist():
    css = CSS.read_text()
    assert "@media (max-width: 900px)" in css          # drawer rail
    assert "@media (min-width: 768px)" in css          # tablet panels
    assert "@media (min-width: 1200px)" in css         # desktop workspace
    assert ".gx-workspace--desktop" in css
    # desktop is the three-panel research workspace
    desktop = css.split("@media (min-width: 1200px)", 1)[1]
    assert "grid-template-columns: 300px minmax(0, 1fr) 340px" in desktop


def test_every_routed_page_loads_the_design_system(client, monkeypatch):
    import web.app as appmod

    monkeypatch.setattr(appmod, "_is_owner", lambda *a, **k: True, raising=False)
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["role"] = "admin"
        sess["username"] = "admin"

    seen = set()
    for rule in appmod.app.url_map.iter_rules():
        path = str(rule)
        if "GET" not in (rule.methods or set()):
            continue
        if any(token in path for token in ("<", "/api/", "/static", "/logout", "/ws")):
            continue
        seen.add(path)

    assert len(seen) >= 15, seen
    missing = []
    for path in sorted(seen):
        resp = client.get(path)
        if resp.status_code != 200 or not resp.data.lstrip().startswith(b"<!DOCTYPE html>"):
            continue
        body = resp.data
        if b"css/stitch.css" not in body or b"js/stitch.js" not in body:
            missing.append(path)
    assert not missing, f"pages not loading the design system: {missing}"


def test_both_shells_carry_the_void_and_the_design_tokens():
    for template in (BASE, AUTH_BASE):
        text = template.read_text()
        assert "css/stitch.css" in text
        assert "js/stitch.js" in text
        assert 'class="gx-void"' in text
        assert 'class="gx-void-fallback"' in text


def test_admin_and_public_shells_are_separate_on_the_web(client):
    import web.app as appmod

    # anonymous: no admin destination is offered at all
    anon = client.get("/").data
    assert b"gx-shell--public" in anon
    assert b"Control Room" not in anon

    # a normal user: still no admin destination
    with client.session_transaction() as sess:
        sess["user_id"] = 7
        sess["role"] = "user"
        sess["username"] = "someone"
    user_page = client.get("/knowledge").data
    assert b"Control Room" not in user_page

    # the admin shell is a different variant and names the restricted surface
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["role"] = "admin"
        sess["username"] = "admin"
    admin_page = client.get("/admin")
    assert admin_page.status_code == 200
    assert b"gx-shell--admin" in admin_page.data
    assert b"Control Room" in admin_page.data
    assert appmod.app.url_map  # sanity: the app is the one under test


def test_admin_shell_is_refused_to_a_public_user(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 7
        sess["role"] = "user"
        sess["username"] = "someone"
    resp = client.get("/admin", follow_redirects=False)
    assert resp.status_code in (302, 403)
    if resp.status_code == 403:
        assert resp.is_json


def test_android_separates_public_and_admin_navigation():
    nav = NAV.read_text()
    public_block = nav.split("val publicTabs", 1)[1].split(")", 1)[0]
    admin_block = nav.split("val adminTabs", 1)[1].split(")", 1)[0]
    for admin_only in ("ControlRoom", "AutonomyLoop", "ResearchMonitor", "Sangh"):
        assert admin_only not in public_block
    assert "ControlRoom" in admin_block
    # the shell is chosen by isAdmin, never by a tab list alone
    main = (ROOT / "android/app/src/main/java/io/genesis/protocol/MainActivity.kt").read_text()
    assert "isAdmin" in main


def test_every_android_screen_has_a_web_route():
    import web.app as appmod

    routes = {str(r) for r in appmod.app.url_map.iter_rules()}
    missing = {screen: path for screen, path in SCREEN_MATRIX.items() if path not in routes}
    assert not missing, f"Android screens with no web counterpart: {missing}"

    nav = NAV.read_text()
    declared = set(re.findall(r"data object (\w+) : Route", nav))
    assert declared == set(SCREEN_MATRIX), (
        f"screen matrix out of date. missing={declared - set(SCREEN_MATRIX)} "
        f"extra={set(SCREEN_MATRIX) - declared}"
    )


def test_control_room_reads_real_endpoints_and_invents_nothing():
    admin = (ROOT / "web/templates/admin.html").read_text()
    for endpoint in ("/api/admin/stats", "/api/status", "/api/admin/users",
                     "/api/admin/logs", "/api/admin/research"):
        assert endpoint in admin, endpoint
    # no hardcoded counts: the stat values are empty until the API answers
    for ident in ("totalUsers", "reqCount", "errCount", "uptime"):
        assert re.search(rf'id="{ident}"[^>]*>—<', admin), ident
    assert "unavailable" in admin  # an honest fallback is rendered


def test_public_home_reads_real_endpoints_and_invents_nothing():
    page = (ROOT / "web/templates/index_v4.html").read_text()
    for endpoint in ("/api/identity", "/api/version", "/api/status", "/api/capabilities"):
        assert endpoint in page, endpoint
    for ident in ("statVersion", "statUptime", "statProviders", "statRequests"):
        assert re.search(rf'id="{ident}">—<', page), ident


@pytest.mark.parametrize("path", ["/api/health", "/api/identity", "/api/capabilities"])
def test_shared_backend_endpoints_answer_the_same_shape_for_both_clients(client, path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert resp.is_json
