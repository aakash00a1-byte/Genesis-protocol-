"""Standing targets and the scheduler that runs them.

The mission runner made execution possible; these tests hold the part that
makes it happen without being asked - and hold the limits that stop it from
becoming an unbounded timer.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from genesis_protocol.mission import (
    MissionScheduler,
    MissionTarget,
    SCHEDULED_OPERATIONS,
    TargetError,
    TargetStore,
)
from genesis_protocol.mission.runner import ToolMissionRunner


def _store(tmp_path, name="targets.json"):
    return TargetStore(str(tmp_path / name))


class TestTargetDefinition:
    def test_interval_and_budget_are_enforced_on_create(self, tmp_path):
        store = _store(tmp_path)
        target = store.add("daily", "calc: 2+2", every_minutes=0, max_runs_per_day=0)
        assert target.every_minutes == 1
        assert target.max_runs_per_day == 1

    def test_empty_goal_is_refused(self, tmp_path):
        with pytest.raises(TargetError):
            _store(tmp_path).add("name", "   ")

    def test_empty_name_is_refused(self, tmp_path):
        with pytest.raises(TargetError):
            _store(tmp_path).add("", "calc: 2+2")

    def test_targets_persist_across_a_restart(self, tmp_path):
        store = _store(tmp_path)
        created = store.add("health", "calc: 1+1", every_minutes=30)
        reopened = _store(tmp_path)
        assert [t.target_id for t in reopened.list()] == [created.target_id]
        assert reopened.get(created.target_id).goal == "calc: 1+1"

    def test_a_corrupt_entry_does_not_hide_the_others(self, tmp_path):
        path = tmp_path / "targets.json"
        path.write_text(json.dumps({"targets": [
            {"name": "broken"},
            {"target_id": "tgt_ok", "name": "fine", "goal": "calc: 1+1"},
        ]}))
        store = TargetStore(str(path))
        assert [t.target_id for t in store.list()] == ["tgt_ok"]


class TestDueAndBudget:
    def _target(self, **kwargs):
        base = dict(target_id="tgt_1", name="n", goal="calc: 2+2", every_minutes=60)
        base.update(kwargs)
        return MissionTarget(**base)

    def test_a_new_target_is_due(self):
        now = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)
        assert self._target().is_due(now) is True

    def test_interval_gates_a_second_run(self):
        now = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)
        target = self._target(last_run_at=now.isoformat())
        assert target.is_due(now + timedelta(minutes=59)) is False
        assert target.is_due(now + timedelta(minutes=60)) is True

    def test_daily_budget_stops_the_target(self):
        now = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)
        target = self._target(max_runs_per_day=2, runs_day=now.date().isoformat(), runs_today=2)
        assert target.is_due(now + timedelta(hours=5)) is False

    def test_budget_resets_on_a_new_day(self):
        target = self._target(max_runs_per_day=1, runs_day="2026-11-23", runs_today=1)
        tomorrow = datetime(2026, 11, 24, 0, 1, tzinfo=timezone.utc)
        assert target.budget_left(tomorrow) == 1
        assert target.is_due(tomorrow) is True

    def test_disabled_target_is_never_due(self):
        now = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)
        assert self._target(enabled=False).is_due(now) is False


class TestScheduler:
    def test_a_due_target_runs_and_is_recorded(self, tmp_path):
        store = _store(tmp_path)
        target = store.add("health", "calc: 6*7", every_minutes=60)
        result = MissionScheduler(store).tick()
        assert result["ran"][0]["status"] == "complete"
        assert store.get(target.target_id).last_status == "complete"
        assert store.get(target.target_id).runs_today == 1

    def test_a_second_tick_in_the_same_minute_does_not_run_again(self, tmp_path):
        store = _store(tmp_path)
        store.add("health", "calc: 6*7", every_minutes=60)
        scheduler = MissionScheduler(store)
        scheduler.tick()
        second = scheduler.tick()
        assert second["ran"] == []
        assert second["skipped"][0]["reason"] == "not due"

    def test_a_target_with_an_unknown_operation_is_recorded_not_crashed(self, tmp_path):
        store = _store(tmp_path)
        target = store.add("bad", "make everything better", every_minutes=60)
        result = MissionScheduler(store).tick()
        assert result["ran"][0]["status"] == "needs_attention"
        assert store.get(target.target_id).last_status == "needs_attention"

    def test_a_scheduled_run_cannot_read_files(self, tmp_path):
        """Least privilege: the timer's allow-list excludes restricted tools."""
        assert "read" not in SCHEDULED_OPERATIONS
        runner = ToolMissionRunner(owner_approved=True, allowed_ops=SCHEDULED_OPERATIONS)

        class Task:
            goal = "read: /etc/passwd"

        result = runner(Task())
        assert result["success"] is False
        assert "allow-listed" in result["error"]

    def test_state_is_written_so_the_next_process_sees_it(self, tmp_path):
        store = _store(tmp_path)
        target = store.add("health", "calc: 1+1", every_minutes=60)
        MissionScheduler(store).tick()
        assert _store(tmp_path).get(target.target_id).runs_today == 1

    def test_a_failing_manager_is_recorded_as_an_error(self, tmp_path):
        store = _store(tmp_path)
        target = store.add("health", "calc: 1+1")

        class BrokenManager:
            def create_mission(self, *a, **k):
                raise RuntimeError("planner exploded")

        scheduler = MissionScheduler(store, manager_factory=BrokenManager)
        result = scheduler.tick()
        assert result["ran"][0]["status"] == "error"
        assert store.get(target.target_id).last_status == "error"


class TestTargetRoutes:
    @pytest.fixture()
    def client(self, tmp_path, monkeypatch):
        import genesis_protocol.agentic.policy as policy
        import web.app as appmod

        monkeypatch.setenv("GLUTEN_MISSION_TARGETS", str(tmp_path / "targets.json"))
        monkeypatch.setenv("GLUTEN_OWNER_IDS", "1")
        monkeypatch.delenv("MISSION_TICK_SECRET", raising=False)
        monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
        monkeypatch.setattr(policy, "_default", None, raising=False)
        appmod.app.config["TESTING"] = True
        return appmod.app.test_client()

    def _login(self, client, user_id):
        with client.session_transaction() as sess:
            sess["user_id"] = user_id
            sess["username"] = "u"

    def test_create_and_list_a_target(self, client):
        self._login(client, 1)
        resp = client.post("/api/mission/targets", json={
            "name": "health", "goal": "calc: 6*7", "every_minutes": 30,
            "max_runs_per_day": 2,
        })
        assert resp.status_code == 201
        listed = client.get("/api/mission/targets").get_json()
        assert [t["name"] for t in listed["targets"]] == ["health"]
        assert "read" not in listed["scheduled_operations"]

    def test_a_non_owner_cannot_create_a_target(self, client):
        self._login(client, 2)
        resp = client.post("/api/mission/targets", json={"name": "x", "goal": "calc: 1+1"})
        assert resp.status_code == 403

    def test_a_target_without_a_goal_is_rejected(self, client):
        self._login(client, 1)
        assert client.post("/api/mission/targets", json={"name": "x"}).status_code == 400

    def test_delete_removes_the_target(self, client):
        self._login(client, 1)
        created = client.post("/api/mission/targets",
                              json={"name": "x", "goal": "calc: 1+1"}).get_json()
        target_id = created["target"]["target_id"]
        assert client.delete(f"/api/mission/targets/{target_id}").status_code == 200
        assert client.get("/api/mission/targets").get_json()["targets"] == []

    def test_delete_of_an_unknown_target_is_404(self, client):
        self._login(client, 1)
        assert client.delete("/api/mission/targets/tgt_nope").status_code == 404

    def test_tick_needs_an_owner_or_the_secret(self, client):
        resp = client.post("/api/mission/targets/tick")
        assert resp.status_code == 403

    def test_tick_accepts_the_shared_secret(self, client, monkeypatch):
        monkeypatch.setenv("MISSION_TICK_SECRET", "tick-secret-value")
        assert client.post("/api/mission/targets/tick").status_code == 403
        resp = client.post("/api/mission/targets/tick",
                           headers={"X-Genesis-Secret": "tick-secret-value"})
        assert resp.status_code == 200
        assert "ran" in resp.get_json()

    def test_owner_tick_runs_a_due_target(self, client):
        self._login(client, 1)
        client.post("/api/mission/targets", json={"name": "h", "goal": "calc: 6*7"})
        body = client.post("/api/mission/targets/tick").get_json()
        assert body["ran"][0]["status"] == "complete"


class TestRelayWiring:
    """The relay is the only process that runs continuously, so it drives ticks."""

    def _relay(self, monkeypatch, **env):
        import importlib.util
        import sys
        from pathlib import Path

        path = Path(__file__).resolve().parent.parent / "scripts" / "relay_loop.py"
        for key in ("TELEGRAM_WEBHOOK_SECRET", "MISSION_TICK_ENABLED",
                    "MISSION_TICK_INTERVAL_SECONDS"):
            monkeypatch.delenv(key, raising=False)
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        spec = importlib.util.spec_from_file_location("relay_loop_mission_test", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules["relay_loop_mission_test"] = module
        spec.loader.exec_module(module)
        return module

    def test_tick_is_skipped_without_the_shared_secret(self, monkeypatch):
        relay = self._relay(monkeypatch)
        calls = []
        monkeypatch.setattr(relay, "_post", lambda *a, **k: calls.append(a) or b"{}")
        relay.mission_tick()
        assert calls == []

    def test_tick_posts_to_the_space_when_configured(self, monkeypatch):
        relay = self._relay(monkeypatch, TELEGRAM_WEBHOOK_SECRET="s3cret")
        seen = {}

        def fake_post(url, payload, timeout=60):
            seen["url"] = url
            return json.dumps({"ran": [{"name": "health", "status": "complete"}],
                               "skipped": []}).encode()

        monkeypatch.setattr(relay, "_post", fake_post)
        relay.mission_tick()
        assert seen["url"].endswith("/api/mission/targets/tick")

    def test_tick_can_be_switched_off(self, monkeypatch):
        relay = self._relay(monkeypatch, TELEGRAM_WEBHOOK_SECRET="s3cret",
                            MISSION_TICK_ENABLED="0")
        calls = []
        monkeypatch.setattr(relay, "_post", lambda *a, **k: calls.append(a) or b"{}")
        relay.mission_tick()
        assert calls == []

    def test_a_failing_tick_never_raises(self, monkeypatch):
        relay = self._relay(monkeypatch, TELEGRAM_WEBHOOK_SECRET="s3cret")

        def boom(*a, **k):
            raise RuntimeError("space unreachable")

        monkeypatch.setattr(relay, "_post", boom)
        relay.mission_tick()  # must not propagate
