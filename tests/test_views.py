"""Per-option views.

Every sidebar entry must render its own surface, not a shared shell with a
different heading. These tests pin that: each page renders for a signed-in
session, carries its own mount points, and loads the view layer.
"""

import hashlib
import re
from pathlib import Path

import pytest

from web.app import app

TEMPLATES = Path(__file__).parent.parent / "web" / "templates"
STATIC = Path(__file__).parent.parent / "web" / "static"

# path -> the API the view reads, so a page cannot silently lose its data source
PAGES = {
    "/models": "/api/identity",
    "/tools": "/api/capabilities",
    "/agents": "/api/skills",
    "/memory": "/api/memory",
    "/history": "/api/chat/conversations",
    "/knowledge": "/api/knowledge",
    "/capabilities": "/api/capabilities",
    "/voice": "/api/voice/status",
    "/files": "/api/capabilities",
    "/prompts": "/api/identity",
}

TEMPLATE_FOR = {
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
            sess["username"] = "view-tester"
            sess["is_admin"] = False
        yield c


@pytest.mark.parametrize("path", sorted(PAGES))
def test_every_page_renders_for_a_signed_in_user(client, path):
    resp = client.get(path)
    assert resp.status_code == 200, f"{path} did not render"
    html = resp.data.decode()
    assert "views.js" in html, f"{path} does not load the view layer"
    assert PAGES[path] in html, f"{path} does not read {PAGES[path]}"


@pytest.mark.parametrize("path", sorted(PAGES))
def test_no_page_is_the_generic_panel(path):
    source = (TEMPLATES / TEMPLATE_FOR[path]).read_text()
    assert 'include "feature_panel.html"' not in source, (
        f"{path} still renders the shared feature panel"
    )


def test_pages_are_distinct():
    """Two options that render identical markup are the bug this replaces."""
    bodies = {}
    for path, name in TEMPLATE_FOR.items():
        source = (TEMPLATES / name).read_text()
        body = source.split("{% block content %}")[1].split("{% endblock %}")[0]
        bodies[path] = hashlib.sha256(body.encode()).hexdigest()
    assert len(set(bodies.values())) == len(bodies), "two views share the same content block"


def test_each_view_has_its_own_mount_points():
    """A view owns its containers; a shared shell would reuse the same ids."""
    ids = {}
    for path, name in TEMPLATE_FOR.items():
        source = (TEMPLATES / name).read_text()
        ids[path] = set(re.findall(r'id="([a-zA-Z][\w-]*)"', source))
        assert ids[path], f"{path} has no mount point"
    shared = set.intersection(*ids.values())
    assert not shared, f"views share mount ids: {sorted(shared)}"


def test_views_css_ships_motion_and_respects_reduced_motion():
    css = (STATIC / "css" / "views.css").read_text()
    for primitive in ("vx-rise", "vx-shimmer", "vx-pulse", "vx-card", "vx-skeleton"):
        assert primitive in css
    assert "prefers-reduced-motion" in css
    assert "animation: none" in css


def test_view_layer_redirects_an_expired_session():
    js = (STATIC / "js" / "views.js").read_text()
    assert "401" in js and "location.href = '/login'" in js


def test_no_view_hardcodes_a_model_name():
    banned = ("llama", "gpt-4", "claude-", "gemini-1", "mixtral")
    for name in TEMPLATE_FOR.values():
        lowered = (TEMPLATES / name).read_text().lower()
        for word in banned:
            assert word not in lowered, f"{name} hardcodes a model name ({word})"
