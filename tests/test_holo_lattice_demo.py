"""The lattice teaching page must teach, and must not overclaim.

It is easy to turn a page like this into a fake "military-grade quantum
encryption" demo. These tests hold the honest version: the page is login-gated,
it says plainly that it is not a cipher, its numbers are computed in the page,
and the live panel reads a real endpoint instead of inventing capability.
"""
import re

import pytest

from web.app import app


@pytest.fixture()
def client():
    app.config.update(TESTING=True)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = 1
        s["username"] = "admin"
        s["is_admin"] = True
    return c


def test_the_page_is_login_gated():
    app.config.update(TESTING=True)
    assert app.test_client().get("/holo/lattice").status_code == 302


def test_the_page_says_it_is_not_a_cipher(client):
    html = client.get("/holo/lattice").get_data(as_text=True)
    assert "Ye page cipher nahi hai" in html
    assert "proof" in html  # it says ML-KEM is not proven secure


def test_the_page_does_not_promise_unbreakable_encryption(client):
    html = client.get("/holo/lattice").get_data(as_text=True).lower()
    for claim in ("military-grade", "unbreakable", "hack-proof", "100% secure"):
        assert claim not in html


def test_the_numbers_are_computed_not_typed(client):
    html = client.get("/holo/lattice").get_data(as_text=True)
    assert "Math.pow(2 * R + 1, d)" in html
    assert "estimateNearestDistance" in html
    assert "sampled" in html.lower()


def test_the_live_panel_reads_a_real_endpoint(client):
    html = client.get("/holo/lattice").get_data(as_text=True)
    assert "fetch('/api/pq/status'" in html
    data = client.get("/api/pq/status").get_json()
    assert isinstance(data["available"], bool)
    if data["available"]:
        assert "ML-KEM-768" in data["algorithm"]
        assert data["public_bytes"] > 0


def test_the_page_is_reachable_from_the_sidebar():
    nav = (__import__("pathlib").Path("web/templates/base_v4.html")).read_text()
    assert 'href="/holo/lattice"' in nav
