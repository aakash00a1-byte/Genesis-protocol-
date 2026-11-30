"""The pinned-data surface, and the production verifier's coverage of it.

`/api/research/datasets` answers one question on the live deployment: is the
data this Space would reason from the data the studies were pinned to? These
tests hold the route, and that the verifier actually checks the surfaces this
release added - a route nobody verifies is a route nobody knows is deployed.
"""
from __future__ import annotations

import sys
from pathlib import Path

from web.app import app

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import verify_production as vp  # noqa: E402


def test_datasets_endpoint_is_public_and_reports_verified_hashes():
    client = app.test_client()
    resp = client.get("/api/research/datasets")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["datasets"], "the endpoint must report the pinned datasets"
    assert all(entry["ok"] for entry in data["datasets"].values())
    assert "mauna_loa_co2_growth" in data["studies"]


def test_datasets_endpoint_carries_no_secret_shaped_string():
    body = app.test_client().get("/api/research/datasets").get_data(as_text=True)
    assert vp.leaks(body) == []


def test_the_verifier_covers_the_new_surfaces():
    gates = dict(vp.ENDPOINTS)
    assert gates["/api/research/datasets"] == "public"
    assert gates["/api/sangh/status"] == "login"
    assert gates["/api/sangh/history"] == "login"


def test_a_broken_dataset_hash_fails_the_substance_check(monkeypatch):
    """A Space whose data no longer matches its pin must not verify."""
    monkeypatch.setattr(vp, "fetch", lambda url, **kwargs: (200, '{"ok": false, '
                                                            '"datasets": {"co2": '
                                                            '{"ok": false}}, '
                                                            '"studies": ["x"]}'))
    checks = {check.name: check for check in vp.check_payload_substance()}
    assert checks["content.datasets"].status == vp.FAIL
    assert "not confirmed" in checks["content.datasets"].detail
