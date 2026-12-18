"""Owner-only control surface for the background runner.

Starting, stopping and ticking the runner are owner actions: a non-owner gets a
JSON 403, and an anonymous caller a JSON 401. The runner instance is injected
so these tests never touch the process-wide one (or its thread).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class _Decision:
    allowed = True
    reason = "ok"


class FakeGate:
    def authorize(self, **kwargs):
        return _Decision()


class FakeKillSwitch:
    def is_engaged(self):
        return False


class RecordingAudit:
    def record(self, *args, **kwargs):
        return {}


@pytest.fixture
def client(monkeypatch, tmp_path):
    import web.app as appmod
    from genesis_protocol.background import runner as runner_mod

    runner = runner_mod.BackgroundRunner(
        interval_s=600,
        gate=FakeGate(),
        kill_switch=FakeKillSwitch(),
        audit=RecordingAudit(),
        store_path=str(tmp_path / "status.json"),
    )
    monkeypatch.setattr(runner_mod, "_runner", runner)
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "1")
    # AgentPolicy reads the owner ids once and caches the instance, so an
    # earlier test file that built it without owners would make every owner
    # route here answer 403. Build it fresh under this test's env.
    from genesis_protocol.agentic import policy as policy_mod

    monkeypatch.setattr(policy_mod, "_default", None)
    appmod.app.config["TESTING"] = True
    yield appmod.app.test_client()
    runner.stop(owner_approved=True)


def _as(client, user_id, username="user"):
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["username"] = username


@pytest.mark.parametrize("method,path", [
    ("get", "/api/background/status"),
    ("post", "/api/background/start"),
    ("post", "/api/background/stop"),
    ("post", "/api/background/tick"),
])
def test_anonymous_is_a_json_401(client, method, path):
    resp = getattr(client, method)(path)
    assert resp.status_code == 401
    assert resp.is_json


@pytest.mark.parametrize("method,path", [
    ("get", "/api/background/status"),
    ("post", "/api/background/start"),
    ("post", "/api/background/stop"),
    ("post", "/api/background/tick"),
])
def test_non_owner_is_a_json_403(client, method, path):
    _as(client, 2, "notowner")
    resp = getattr(client, method)(path)
    assert resp.status_code == 403
    assert resp.is_json


def test_owner_sees_the_runner_state(client):
    _as(client, 1, "owner")
    body = client.get("/api/background/status").get_json()
    assert body["running"] is False
    assert body["ticks"] == 0
    assert "work_kinds" in body


def test_owner_can_tick_start_and_stop(client):
    _as(client, 1, "owner")

    ticked = client.post("/api/background/tick").get_json()
    assert ticked["ok"] is True
    assert ticked["action"] == "diagnostics_scan"

    started = client.post("/api/background/start").get_json()
    assert started["started"] is True

    stopped = client.post("/api/background/stop", json={"reason": "test"}).get_json()
    assert stopped["stopped"] is True
    assert stopped["running"] is False


def test_capabilities_reports_the_live_runner_state(client):
    _as(client, 1, "owner")
    before = client.get("/api/capabilities").get_json()
    assert before["background_autonomy"] is False
    assert before["background"]["running"] is False

    client.post("/api/background/start")
    during = client.get("/api/capabilities").get_json()
    assert during["background_autonomy"] is True
    assert during["background"]["thread_alive"] is True
