"""The recovery routes must run, not raise an undefined name.

``POST /api/recovery/escrow`` called ``base64.b64decode`` without importing
``base64``, so an owner's escrow enrolment died with a ``NameError`` (HTTP 500)
before the escrow module was ever reached. These tests drive the real Flask
routes, so a missing import fails here instead of in production.
"""
from __future__ import annotations

import pytest

from web.app import app

RECOVERY_GET_ROUTES = (
    "/api/recovery/status",
    "/api/recovery/backups",
    "/api/recovery/audit",
    "/api/recovery/escrow",
)


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "1")
    monkeypatch.setenv("GENESIS_BACKUP_KEY", "test-backup-key")
    monkeypatch.setenv("GENESIS_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("GENESIS_VAULT_DIR", str(tmp_path / "backups"))

    import genesis_protocol.agentic.policy as policy

    policy._default = None
    app.config.update(TESTING=True)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "admin"
        sess["role"] = "admin"
    yield c
    policy._default = None


@pytest.mark.parametrize("path", RECOVERY_GET_ROUTES)
def test_recovery_routes_require_a_session(path):
    app.config.update(TESTING=True)
    assert app.test_client().get(path).status_code == 401


@pytest.mark.parametrize("path", RECOVERY_GET_ROUTES)
def test_recovery_routes_answer_an_owner(client, path):
    assert client.get(path).status_code == 200


def test_escrow_post_validates_base64_instead_of_raising(client):
    # A malformed key is a 400 from the route's own validation. Before the
    # import fix this path raised NameError and answered 500.
    response = client.post("/api/recovery/escrow", json={"public_b64": "not-base64!!"})
    assert response.status_code == 400
    assert "public_b64" in response.get_json()["error"]


def test_escrow_post_refuses_without_a_configured_backup_key(client, monkeypatch):
    monkeypatch.delenv("GENESIS_BACKUP_KEY", raising=False)
    response = client.post("/api/recovery/escrow", json={"public_b64": "AAAA"})
    assert response.status_code == 400
    assert "GENESIS_BACKUP_KEY" in response.get_json()["error"]
