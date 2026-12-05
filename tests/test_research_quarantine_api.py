from __future__ import annotations

from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.research.quarantine import FindingQuarantine
from web.app import app as flask_app
import web.app as web_module


class _Cursor:
    def fetchone(self):
        return {"id": 7}


class _Connection:
    def execute(self, *_args, **_kwargs):
        return _Cursor()

    def close(self):
        pass


def _login(client, user_id=7):
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = f"user-{user_id}"
        session["role"] = "user"


def test_quarantine_status_requires_authentication(monkeypatch):
    flask_app.config.update(TESTING=True)
    client = flask_app.test_client()

    response = client.get("/api/admin/research/quarantine/f-1")

    assert response.status_code == 401


def test_quarantine_status_returns_real_ledger_for_allowlisted_user(
    tmp_path, monkeypatch
):
    ledger_path = tmp_path / "research-ledger.jsonl"
    ledger = ResearchLedger(str(ledger_path))
    FindingQuarantine(ledger).quarantine(
        "f-1", "sk-abcdefghijklmnopqrstuvwxyz123456", "a" * 64, "test-reviewer"
    )
    monkeypatch.setenv("GLUTEN_RESEARCH_LEDGER", str(ledger_path))
    monkeypatch.setenv("GLUTEN_RESEARCH_OWNER_USER_IDS", "7")
    monkeypatch.setenv("GLUTEN_RESEARCH_REVIEWER_USER_IDS", "8")
    monkeypatch.setattr(web_module, "get_db", lambda: _Connection())

    flask_app.config.update(TESTING=True)
    client = flask_app.test_client()
    _login(client)

    response = client.get("/api/admin/research/quarantine/f-1")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["finding_id"] == "f-1"
    assert payload["status"] == "quarantined"
    assert len(payload["history"]) == 1
    assert payload["history"][0]["payload"]["reason"] == "<redacted>"
    assert payload["ledger"]["ok"] is True
    assert payload["authentication"] == "flask_session_or_db_backed_bearer"
    assert payload["authorization"] == "active_flask_user_id_allowlist"
    assert payload["owner_allowlist_configured"] is True
    assert payload["reviewer_allowlist_configured"] is True


def test_quarantine_status_denies_authenticated_non_allowlisted_user(
    monkeypatch,
):
    monkeypatch.setenv("GLUTEN_RESEARCH_OWNER_USER_IDS", "11")
    monkeypatch.setenv("GLUTEN_RESEARCH_REVIEWER_USER_IDS", "12")
    monkeypatch.setattr(web_module, "get_db", lambda: _Connection())

    flask_app.config.update(TESTING=True)
    client = flask_app.test_client()
    _login(client, user_id=7)

    response = client.get("/api/admin/research/quarantine/f-1")

    assert response.status_code == 403
    assert response.get_json()["error"] == "research quarantine access denied"

def test_default_research_components_share_configured_ledger_path(
    tmp_path, monkeypatch
):
    from genesis_protocol.research.engine import ResearchEngine

    ledger_path = tmp_path / "shared-research-ledger.jsonl"
    monkeypatch.setenv("GLUTEN_RESEARCH_LEDGER", str(ledger_path))

    ledger = ResearchLedger()
    engine = ResearchEngine()

    assert ledger.path == str(ledger_path)
    assert engine.ledger.path == str(ledger_path)
    ledger.append("cycle-1", "test.event", {"ok": True})
    assert engine.ledger.entries()[0]["kind"] == "test.event"
