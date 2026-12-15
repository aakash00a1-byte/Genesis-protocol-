"""Design consistency between the web surfaces (and with the Android app).

The web app used to stack seven stylesheets -- app, stitch, holo, cinematic,
alien, holo-v2, control-room -- each redefining the same classes, on top of a
Stitch token layer shared with the Android app. Which rule won depended on load
order, and several sheets referenced tokens that no longer existed. That stack
was replaced by one design system (``web/static/css/genesis-ui.css``) plus one
view layer (``views.css``).

These tests hold the properties that made the old stack expensive:

- every routed page loads the one system, and nothing loads a removed sheet;
- every ``var(--token)`` a stylesheet uses is actually defined;
- motion degrades under ``prefers-reduced-motion``;
- the public and admin surfaces stay separate;
- Android keeps its own theme (these changes do not restyle it), but its route
  matrix and its public/admin split still line up with the web.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "android/app/src/main/java/io/genesis/protocol/ui/Theme.kt"
NAV = ROOT / "android/app/src/main/java/io/genesis/protocol/ui/AppNav.kt"
CSS_DIR = ROOT / "web/static/css"
CSS = CSS_DIR / "genesis-ui.css"
VIEWS_CSS = CSS_DIR / "views.css"
BASE = ROOT / "web/templates/base_v4.html"
AUTH_BASE = ROOT / "web/templates/auth_base.html"
TEMPLATES = ROOT / "web/templates"

# Sheets and scripts the single-system rewrite removed. A template that links
# one of them renders unstyled or throws, so the link must never come back.
REMOVED_ASSETS = (
    "css/app.css", "css/stitch.css", "css/holo.css", "css/cinematic.css",
    "css/alien.css", "css/holo-v2.css", "css/control-room.css",
    "js/stitch.js", "js/holo.js", "js/holo-data.js", "js/alien.js",
    "js/holo-core.js", "js/cinematic.js",
)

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


def _defined_tokens() -> set[str]:
    text = CSS.read_text()
    root = text.split(":root {", 1)[1].split("}", 1)[0]
    return set(re.findall(r"(--[\w-]+)\s*:", root))


def test_every_token_a_stylesheet_uses_is_defined():
    """The old sheets used --border and --radius-xl after app.css was gone, so
    every rule that referenced them silently did nothing."""
    defined = _defined_tokens()
    assert len(defined) > 25, f"suspiciously small token set: {sorted(defined)}"
    sources = list(CSS_DIR.glob("*.css")) + list(TEMPLATES.glob("*.html"))
    missing = []
    for path in sources:
        for token in re.findall(r"var\((--[\w-]+)", path.read_text()):
            if token not in defined:
                missing.append((path.name, token))
    assert not missing, f"undefined tokens: {sorted(set(missing))}"


def test_no_template_loads_a_removed_stylesheet_or_script():
    offenders = []
    for path in TEMPLATES.glob("*.html"):
        text = path.read_text()
        for asset in REMOVED_ASSETS:
            if asset in text:
                offenders.append((path.name, asset))
    assert not offenders, f"templates still load removed assets: {offenders}"


def test_both_shells_carry_the_design_system():
    for template in (BASE, AUTH_BASE):
        text = template.read_text()
        assert "css/genesis-ui.css" in text, template.name
        assert 'rel="preconnect"' in text, template.name
        assert "family=Inter" in text, template.name
    assert 'class="gx-shell"' in BASE.read_text()
    assert 'class="auth-card"' in AUTH_BASE.read_text()


def test_reduced_motion_is_respected_by_the_design_system():
    for sheet in (CSS, VIEWS_CSS):
        text = sheet.read_text()
        assert "prefers-reduced-motion: reduce" in text, sheet.name


def test_content_is_never_hidden_without_javascript():
    """No bare [data-gx-reveal] rule: the pages animate in only when a class is
    added, so a browser without JS still shows everything."""
    text = CSS.read_text() + VIEWS_CSS.read_text()
    assert re.search(r"^\[data-gx-reveal\]\s*\{[^}]*opacity:\s*0", text, re.M) is None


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
        if b"css/genesis-ui.css" not in resp.data:
            missing.append(path)
    assert not missing, f"pages not loading the design system: {missing}"


def test_admin_and_public_shells_are_separate_on_the_web(client):
    import web.app as appmod

    # anonymous: no admin destination is offered at all
    anon = client.get("/").data
    assert b'href="/admin"' not in anon

    # a normal user: still no admin destination
    with client.session_transaction() as sess:
        sess["user_id"] = 7
        sess["role"] = "user"
        sess["username"] = "someone"
    user_page = client.get("/knowledge").data
    assert b'href="/admin"' not in user_page

    # the admin shell names the restricted surface
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["role"] = "admin"
        sess["username"] = "admin"
    admin_page = client.get("/admin")
    assert admin_page.status_code == 200
    assert b'href="/admin"' in admin_page.data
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


def test_android_theme_still_defines_its_own_palette():
    """The web was restyled; Android was not. Keep its palette self-consistent
    so the divergence is a decision, not an accident."""
    text = THEME.read_text()
    palette = text.split("object GenesisPalette", 1)[1].split("}", 1)[0]
    colors = re.findall(r"val\s+(\w+)\s*=\s*Color\(0x([0-9A-Fa-f]{8})\)", palette)
    assert len(colors) >= 20, f"unexpected palette size: {len(colors)}"
    assert len({name for name, _ in colors}) == len(colors), "duplicate colour names"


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
    admin = (TEMPLATES / "admin.html").read_text()
    for endpoint in ("/api/admin/stats", "/api/status", "/api/admin/users",
                     "/api/admin/logs", "/api/admin/research"):
        assert endpoint in admin, endpoint
    # no hardcoded counts: the stat values are empty until the API answers
    for ident in ("totalUsers", "reqCount", "errCount", "uptime"):
        assert re.search(rf'id="{ident}"[^>]*>—<', admin), ident
    assert "unavailable" in admin  # an honest fallback is rendered


def test_public_home_reads_real_endpoints_and_invents_nothing():
    page = (TEMPLATES / "index_v4.html").read_text()
    for endpoint in ("/api/identity", "/api/version", "/api/status", "/api/capabilities"):
        assert endpoint in page, endpoint
    for ident in ("statVersion", "statUptime", "statProviders", "statRequests"):
        assert re.search(rf'id="{ident}">—<', page), ident


@pytest.mark.parametrize("path", ["/api/health", "/api/identity", "/api/capabilities"])
def test_shared_backend_endpoints_answer_the_same_shape_for_both_clients(client, path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert resp.is_json
