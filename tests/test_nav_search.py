"""The sidebar search box.

A navigation list that cannot be searched is the usual complaint once it has
more than about eight entries. These tests pin the markup the script needs, the
behaviour contract in the script, and the fact that it is loaded at all.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from web.app import app

STATIC = Path(__file__).resolve().parent.parent / "web" / "static"
NAV_JS = STATIC / "js" / "nav-search.js"


@pytest.fixture
def client():
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess["user_id"] = 1
            sess["username"] = "nav-tester"
            sess["is_admin"] = False
        yield c


def test_search_box_is_rendered_on_every_view(client):
    html = client.get("/models").data.decode()
    assert 'id="navSearch"' in html
    assert 'class="gx-nav__search"' in html
    assert 'id="navEmpty"' in html
    assert "js/nav-search.js" in html


def test_search_box_sits_before_the_nav_list(client):
    html = client.get("/tools").data.decode()
    assert html.index('id="navSearch"') < html.index('<nav class="gx-nav">')


def test_script_filters_on_label_and_path():
    js = NAV_JS.read_text()
    assert ".gx-nav__link" in js
    assert "href" in js, "a path like /memory should match too"
    assert "hidden" in js
    assert ".gx-nav__section" in js, "empty groups must disappear with their links"
    assert "navEmpty" in js


def test_keyboard_shortcuts_are_present_and_do_not_hijack_typing():
    js = NAV_JS.read_text()
    assert "'/'" in js or '"/"' in js
    assert "'k'" in js.lower()
    assert "Escape" in js
    assert "INPUT" in js and "TEXTAREA" in js, "typing in a textarea must not steal the slash"


def test_mobile_rail_opens_when_search_is_used():
    js = NAV_JS.read_text()
    assert "data-gx-rail-toggle" in js
    assert "offsetParent" in js, "focusing a hidden rail must open it first"


def test_style_hides_filtered_links():
    css = (STATIC / "css" / "genesis-ui.css").read_text()
    assert ".gx-nav__link[hidden]" in css
    assert ".gx-nav__section[hidden]" in css
    assert "!important" in css, "the link rule sets display, so hiding needs to win"
