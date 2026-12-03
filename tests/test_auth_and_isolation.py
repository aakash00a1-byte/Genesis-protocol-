"""Authentication, authorization and isolation across the public and admin surfaces.

Two live-facing risks are pinned here:

* a public (non-admin) account could read internal Sangh deliberations and could
  start a multi-model deliberation, which spends provider credit;
* conversation history is per user, so one account must never receive another
  account's turns as prompt context.

Everything drives the real Flask routes and the real decorators.
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as appmod

    monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
    monkeypatch.setenv("GLUTEN_RESEARCH_LEDGER", str(tmp_path / "ledger.jsonl"))
    appmod.app.config["TESTING"] = True
    appmod.app.config["WTF_CSRF_ENABLED"] = False
    return appmod.app.test_client()


def _as_role(client, role, user_id=1):
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["username"] = "someone"
        sess["role"] = role


def _register(client, username=None, password="Test-pass-123"):
    username = username or f"user_{uuid.uuid4().hex[:8]}"
    return client.post(
        "/register",
        json={"username": username, "email": f"{username}@example.test", "password": password},
    )


class TestRegistrationAndLogin:
    def test_a_new_public_account_can_register(self, client):
        resp = _register(client)
        assert resp.status_code in (200, 201), resp.data[:300]
        body = resp.get_json() or {}
        assert body.get("success") is True or body.get("user_id") or body.get("username")

    def test_login_with_a_new_account(self, client):
        username = f"user_{uuid.uuid4().hex[:8]}"
        _register(client, username)
        resp = client.post("/login", json={"username": username, "password": "Test-pass-123"})
        assert resp.status_code == 200, resp.data[:300]
        assert (resp.get_json() or {}).get("success") is True

    def test_a_new_account_is_never_an_admin(self, client):
        username = f"user_{uuid.uuid4().hex[:8]}"
        _register(client, username)
        client.post("/login", json={"username": username, "password": "Test-pass-123"})
        with client.session_transaction() as sess:
            assert sess.get("role") != "admin"
        assert client.get("/api/admin/stats").status_code == 403

    def test_login_with_a_wrong_password_is_refused(self, client):
        username = f"user_{uuid.uuid4().hex[:8]}"
        _register(client, username)
        resp = client.post("/login", json={"username": username, "password": "wrong-password"})
        assert resp.status_code == 401
        with client.session_transaction() as sess:
            assert "user_id" not in sess


class TestAdminAuthorization:
    ADMIN_GET = ("/api/admin/stats", "/api/admin/users", "/api/admin/logs", "/api/admin/research")

    @pytest.mark.parametrize("endpoint", ADMIN_GET)
    def test_public_user_is_refused_json(self, client, endpoint):
        _as_role(client, "user")
        resp = client.get(endpoint)
        assert resp.status_code == 403
        assert resp.is_json

    @pytest.mark.parametrize("endpoint", ADMIN_GET)
    def test_anonymous_is_refused_json(self, client, endpoint):
        resp = client.get(endpoint)
        assert resp.status_code == 401
        assert resp.is_json

    def test_sangh_history_is_not_public(self, client):
        _as_role(client, "user")
        resp = client.get("/api/sangh/history")
        assert resp.status_code == 403

    def test_sangh_deliberation_is_not_public(self, client):
        _as_role(client, "user")
        resp = client.post("/api/sangh/deliberate", json={"question": "is vacuum energy real"})
        assert resp.status_code == 403

    def test_admin_can_read_the_research_monitor(self, client):
        _as_role(client, "admin")
        resp = client.get("/api/admin/research")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["available"] is True
        # Nothing recorded yet must read as nothing recorded, not as a demo cycle.
        assert body["cycles"] == []
        assert body["cycle_count"] == 0


class TestChatIsolation:
    def test_chat_history_endpoint_is_scoped_to_the_caller(self, client):
        import web.app as appmod

        conn = appmod.get_db()
        conn.execute(
            "INSERT INTO chat_history (user_id, message, response) VALUES (?, ?, ?)",
            (9001, "user 9001 private question", "user 9001 answer"),
        )
        conn.commit()
        row_id = conn.execute("SELECT MAX(id) FROM chat_history").fetchone()[0]
        conn.close()

        _as_role(client, "user", user_id=9002)
        resp = client.get(f"/api/chat/history/{row_id}")
        assert resp.status_code == 404

    def test_prompt_context_comes_from_the_callers_own_rows(self, client, monkeypatch):
        import web.app as appmod
        import genesis_protocol.ai.agent as agent_module
        from genesis_protocol.ai.conversation import load_db_turns

        conn = appmod.get_db()
        conn.execute(
            "INSERT INTO chat_history (user_id, message, response) VALUES (?, ?, ?)",
            (9101, "user 9101 secret", "user 9101 answer"),
        )
        conn.execute(
            "INSERT INTO chat_history (user_id, message, response) VALUES (?, ?, ?)",
            (9102, "user 9102 own turn", "user 9102 answer"),
        )
        conn.commit()

        seen = {}

        class FakeAgent:
            async def process(self, query, chat_id=0, user_id=0, force_mode=None, history=None):
                seen["history"] = history

                class R:
                    success = True
                    response = "ok"
                    model_used = "fake"
                    provider_used = "fake"
                    quality_score = 1.0
                    mode = "normal"

                return R()

        monkeypatch.setattr(agent_module, "get_genesis_agent", lambda: FakeAgent())
        _as_role(client, "user", user_id=9102)
        client.post("/api/chat", json={"message": "hello there"})

        joined = json.dumps(seen.get("history") or [])
        assert "user 9102 own turn" in joined
        assert "user 9101 secret" not in joined

        # And the loader itself is scoped, independent of the route.
        turns = load_db_turns(appmod.get_db(), 9102, limit=10)
        assert all("9101" not in t["content"] for t in turns)


class TestUnavailableBackendIsLabelled:
    def test_research_monitor_reports_an_unreadable_ledger_instead_of_faking(self, client, monkeypatch):
        import genesis_protocol.research.ledger as ledger_module

        def boom(*args, **kwargs):
            raise OSError("internal detail: /var/secret/ledger.jsonl")

        monkeypatch.setattr(ledger_module.ResearchLedger, "entries", boom)
        _as_role(client, "admin")
        body = client.get("/api/admin/research").get_json()
        assert body["available"] is False
        assert "unreadable" in body["reason"]
        assert body["cycles"] == []
        # the exception text stays in the log; the response names only the type
        assert "OSError" in body["reason"]
        assert "/var/secret" not in body["reason"]


class TestEntityStateIsNotPublic:
    """A visitor must not mutate or export the entity's stored state."""

    WRITE_ROUTES = (
        ("get", "/api/snapshot"),
        ("get", "/api/archive"),
        ("post", "/api/preservation/preserve"),
    )

    @pytest.mark.parametrize("method,path", WRITE_ROUTES)
    def test_anonymous_is_refused(self, client, method, path):
        resp = getattr(client, method)(path)
        assert resp.status_code in (401, 403), f"{path} answered {resp.status_code}"

    def test_anonymous_cannot_delete_a_snapshot(self, client):
        assert client.delete("/api/snapshot/anything").status_code in (401, 403, 404)

    def test_anonymous_cannot_export_the_archive(self, client):
        assert client.post("/api/archive/export", json={}).status_code in (401, 403)

    def test_anonymous_cannot_write_a_memory_timeline_entry(self, client):
        assert client.post("/api/timeline/milestone", json={"title": "x"}).status_code in (401, 403)


class TestChatHistoryShape:
    def test_history_is_returned_under_the_key_clients_read(self, client):
        import web.app as appmod

        conn = appmod.get_db()
        conn.execute(
            "INSERT INTO chat_history (user_id, message, response) VALUES (?, ?, ?)",
            (9201, "q", "a"),
        )
        conn.commit()
        conn.close()

        _as_role(client, "user", user_id=9201)
        body = client.get("/api/chat/history").get_json()
        assert "history" in body, body.keys()
        assert body["history"][0]["message"] == "q"
        assert "total" in body and "page" in body

    def test_only_one_handler_serves_the_route(self):
        """A duplicate route silently shadowed the real handler."""
        import web.app as appmod

        handlers = [r.endpoint for r in appmod.app.url_map.iter_rules() if str(r) == "/api/chat/history"]
        assert len(handlers) == 1, handlers
