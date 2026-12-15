"""A failing target must reach the owner without anyone opening the app.

The scheduler already records failures, but a record nobody reads is not an
alert: ``/target list`` and the log are both pull-based, so a target that broke
at 03:00 stayed invisible. These tests hold the push side.

Division of labour, deliberately: the Space decides *whether* an alert is due
(it owns the per-target state and the repeat window), the relay only formats and
sends. So a second transport cannot duplicate or drop an alert, and the
"should we speak?" decision is testable without any network.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from genesis_protocol.mission import (
    ALERT_REPEAT_SECONDS,
    FAILED_STATUSES,
    MissionScheduler,
    MissionTarget,
    TargetStore,
)

RELAY_PATH = Path(__file__).resolve().parent.parent / "scripts" / "relay_loop.py"
NOW = datetime(2026, 12, 15, 14, 32, tzinfo=timezone.utc)


def _store(tmp_path):
    return TargetStore(str(tmp_path / "targets.json"))


class _FailingManager:
    """A manager whose mission run always needs attention."""

    def create_mission(self, goal, owner_id=None):
        return {"goal": goal, "owner_id": owner_id}

    def run_mission(self, mission, **kwargs):
        return {
            "mission_id": "mis_1",
            "status": "needs_attention",
            "steps_used": 1,
            "ran": [{"task_id": "t1", "status": "failed",
                     "reasons": ["unknown operation 'make it better'"]}],
        }


class _CompleteManager:
    def create_mission(self, goal, owner_id=None):
        return {"goal": goal, "owner_id": owner_id}

    def run_mission(self, mission, **kwargs):
        return {"mission_id": "mis_2", "status": "complete", "steps_used": 1,
                "ran": [{"task_id": "t1", "status": "done"}]}


class TestAlertDecision:
    def _target(self, **kwargs):
        base = dict(target_id="tgt_1", name="daily", goal="calc: 6*7", every_minutes=1)
        base.update(kwargs)
        return MissionTarget(**base)

    def test_first_failure_alerts(self):
        target = self._target()
        assert target.needs_alert(NOW, "needs_attention") is True

    def test_success_never_alerts(self):
        assert self._target().needs_alert(NOW, "complete") is False

    def test_same_failure_is_not_repeated_inside_the_window(self):
        target = self._target()
        target.record_alert(NOW, "needs_attention")
        assert target.needs_alert(NOW + timedelta(minutes=5), "needs_attention") is False

    def test_same_failure_is_repeated_after_the_window(self):
        target = self._target()
        target.record_alert(NOW, "needs_attention")
        later = NOW + timedelta(seconds=ALERT_REPEAT_SECONDS + 1)
        assert target.needs_alert(later, "needs_attention") is True

    def test_a_different_failure_kind_alerts_immediately(self):
        target = self._target()
        target.record_alert(NOW, "needs_attention")
        assert target.needs_alert(NOW + timedelta(minutes=1), "blocked") is True

    def test_a_recovery_re_arms_the_alert(self):
        target = self._target()
        target.record_alert(NOW, "needs_attention")
        target.record(NOW + timedelta(minutes=1), "complete", 1)
        assert target.last_alert_at is None
        assert target.needs_alert(NOW + timedelta(minutes=2), "needs_attention") is True

    def test_alert_state_survives_a_restart(self, tmp_path):
        store = _store(tmp_path)
        target = store.add("daily", "calc: 6*7", every_minutes=1)
        target.record_alert(NOW, "needs_attention")
        store.save()
        reopened = _store(tmp_path).get(target.target_id)
        assert reopened.last_alert_status == "needs_attention"
        assert reopened.needs_alert(NOW + timedelta(minutes=5), "needs_attention") is False


class TestSchedulerEmitsAlerts:
    def test_a_failing_run_carries_an_alert_with_the_reason(self, tmp_path):
        store = _store(tmp_path)
        store.add("daily", "calc: 6*7", every_minutes=1)
        result = MissionScheduler(store, manager_factory=_FailingManager).tick(NOW)
        alert = result["ran"][0]["alert"]
        assert alert["name"] == "daily"
        assert alert["goal"] == "calc: 6*7"
        assert alert["status"] == "needs_attention"
        assert "unknown operation" in alert["error"]
        assert alert["at"] == NOW.isoformat()

    def test_a_successful_run_carries_no_alert(self, tmp_path):
        store = _store(tmp_path)
        store.add("daily", "calc: 6*7", every_minutes=1)
        result = MissionScheduler(store, manager_factory=_CompleteManager).tick(NOW)
        assert "alert" not in result["ran"][0]

    def test_a_second_failing_tick_is_suppressed(self, tmp_path):
        store = _store(tmp_path)
        store.add("daily", "calc: 6*7", every_minutes=1)
        scheduler = MissionScheduler(store, manager_factory=_FailingManager)
        scheduler.tick(NOW)
        second = scheduler.tick(NOW + timedelta(minutes=2))
        assert second["ran"][0]["status"] == "needs_attention"
        assert "alert" not in second["ran"][0], "a repeat must not page the owner"

    def test_a_crash_is_alerted_as_an_error(self, tmp_path):
        store = _store(tmp_path)
        store.add("daily", "calc: 6*7", every_minutes=1)

        class Broken:
            def create_mission(self, *a, **k):
                raise RuntimeError("planner exploded")

        result = MissionScheduler(store, manager_factory=Broken).tick(NOW)
        alert = result["ran"][0]["alert"]
        assert alert["status"] == "error"
        assert "planner exploded" in alert["error"]

    def test_the_tick_still_answers_when_the_store_cannot_be_written(
        self, tmp_path, monkeypatch
    ):
        """A failed alert must never turn a run into a crash."""

        def explode(*a, **k):
            raise OSError("read-only filesystem")

        store = _store(tmp_path)
        store.add("daily", "calc: 6*7", every_minutes=1)
        monkeypatch.setattr("os.replace", explode)
        result = MissionScheduler(store, manager_factory=_FailingManager).tick(NOW)
        assert result["ran"][0]["alert"]["status"] == "needs_attention"


def _load_relay(monkeypatch, **env):
    for key in (
        "HF_SPACE_URL",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_ADMIN_ID",
        "RELAY_STATE_FILE",
        "TELEGRAM_WEBHOOK_SECRET",
        "RELAY_ACTIVE_START_HOUR",
        "RELAY_ACTIVE_END_HOUR",
        "RELAY_TIMEZONE",
        "RELAY_IGNORE_ACTIVE_WINDOW",
        "MISSION_TICK_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    spec = importlib.util.spec_from_file_location("relay_loop_alert_test", RELAY_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["relay_loop_alert_test"] = module
    spec.loader.exec_module(module)
    return module


def _alert_entry(**over):
    alert = {
        "target_id": "tgt_1",
        "name": "daily",
        "goal": "calc: 6*7",
        "status": "needs_attention",
        "error": "unknown operation 'make it better'",
        "at": "2026-12-15T14:32:00+00:00",
    }
    alert.update(over)
    return {"target_id": "tgt_1", "name": "daily", "status": alert["status"], "alert": alert}


class TestRelayFormatting:
    def test_the_message_names_the_target_the_goal_and_the_error(self, monkeypatch):
        relay = _load_relay(monkeypatch)
        text = relay.build_target_failure_alert(_alert_entry())
        assert 'Target "daily" failed at 2026-12-15 14:32 UTC' in text
        assert "Goal: calc: 6*7" in text
        assert "Error: unknown operation" in text
        assert "Status: needs_attention" in text

    def test_a_success_formats_to_nothing(self, monkeypatch):
        relay = _load_relay(monkeypatch)
        entry = {"target_id": "tgt_1", "name": "daily", "status": "complete"}
        assert relay.build_target_failure_alert(entry) is None

    def test_a_suppressed_repeat_formats_to_nothing(self, monkeypatch):
        relay = _load_relay(monkeypatch)
        entry = {"target_id": "tgt_1", "name": "daily", "status": "needs_attention"}
        assert relay.build_target_failure_alert(entry) is None

    def test_a_missing_error_still_produces_a_usable_message(self, monkeypatch):
        relay = _load_relay(monkeypatch)
        text = relay.build_target_failure_alert(_alert_entry(error=""))
        assert "Error:" not in text
        assert "Status: needs_attention" in text

    def test_an_unparseable_timestamp_does_not_raise(self, monkeypatch):
        relay = _load_relay(monkeypatch)
        text = relay.build_target_failure_alert(_alert_entry(at="not-a-time"))
        assert "not-a-time" in text

    def test_a_secret_in_the_error_is_redacted(self, monkeypatch):
        relay = _load_relay(monkeypatch, TELEGRAM_BOT_TOKEN="123:AAsecret")
        entry = _alert_entry(error="call failed for https://api.example.com/?token=AAsecret")
        text = relay.build_target_failure_alert(entry)
        assert "AAsecret" not in text

    def test_the_relay_failure_list_matches_the_scheduler(self, monkeypatch):
        relay = _load_relay(monkeypatch)
        assert set(relay.FAILED_STATUS) == set(FAILED_STATUSES)


class TestRelayDelivery:
    def _run(self, monkeypatch, payload, admin="42"):
        relay = _load_relay(
            monkeypatch,
            HF_SPACE_URL="https://space.example",
            TELEGRAM_BOT_TOKEN="123:abc",
            TELEGRAM_ADMIN_ID=admin,
            TELEGRAM_WEBHOOK_SECRET="s3cret",
        )
        sent: list[tuple[str, str]] = []
        monkeypatch.setattr(relay, "_post", lambda *a, **k: json.dumps(payload).encode())
        monkeypatch.setattr(
            relay, "_telegram_send", lambda chat, text: sent.append((chat, text)) or True
        )
        relay.mission_tick()
        return relay, sent

    def test_a_failure_is_sent_to_the_admin(self, monkeypatch):
        _, sent = self._run(monkeypatch, {"ran": [_alert_entry()]})
        assert len(sent) == 1
        assert sent[0][0] == "42"
        assert "needs_attention" in sent[0][1]

    def test_a_success_sends_nothing(self, monkeypatch):
        _, sent = self._run(
            monkeypatch,
            {"ran": [{"target_id": "tgt_1", "name": "daily", "status": "complete"}]},
        )
        assert sent == []

    def test_a_suppressed_repeat_sends_nothing(self, monkeypatch):
        _, sent = self._run(
            monkeypatch,
            {"ran": [{"target_id": "tgt_1", "name": "daily", "status": "needs_attention"}]},
        )
        assert sent == []

    def test_no_admin_means_no_send_and_no_crash(self, monkeypatch, capsys):
        _, sent = self._run(monkeypatch, {"ran": [_alert_entry()]}, admin="")
        assert sent == []
        assert "TELEGRAM_ADMIN_ID is not set" in capsys.readouterr().out

    def test_a_send_failure_is_logged_not_raised(self, monkeypatch, capsys):
        relay = _load_relay(
            monkeypatch,
            HF_SPACE_URL="https://space.example",
            TELEGRAM_BOT_TOKEN="123:abc",
            TELEGRAM_ADMIN_ID="42",
            TELEGRAM_WEBHOOK_SECRET="s3cret",
        )
        monkeypatch.setattr(
            relay, "_post", lambda *a, **k: json.dumps({"ran": [_alert_entry()]}).encode()
        )

        def boom(chat, text):
            raise RuntimeError("telegram down")

        monkeypatch.setattr(relay, "_telegram_send", boom)
        relay.mission_tick()  # must not raise: replies still need delivering
        assert "mission tick failed" in capsys.readouterr().out

    def test_the_alert_ignores_the_active_hours_window(self, monkeypatch):
        """A target that broke at 03:00 is exactly what the owner cannot see."""
        monkeypatch.setenv("RELAY_ACTIVE_START_HOUR", "10")
        monkeypatch.setenv("RELAY_ACTIVE_END_HOUR", "22")
        relay = _load_relay(
            monkeypatch,
            HF_SPACE_URL="https://space.example",
            TELEGRAM_BOT_TOKEN="123:abc",
            TELEGRAM_ADMIN_ID="42",
            TELEGRAM_WEBHOOK_SECRET="s3cret",
            RELAY_ACTIVE_START_HOUR="10",
            RELAY_ACTIVE_END_HOUR="22",
        )
        monkeypatch.setattr(
            relay, "within_active_window", lambda now=None: False
        )
        sent: list[tuple[str, str]] = []
        monkeypatch.setattr(
            relay, "_post", lambda *a, **k: json.dumps({"ran": [_alert_entry()]}).encode()
        )
        monkeypatch.setattr(
            relay, "_telegram_send", lambda chat, text: sent.append((chat, text)) or True
        )
        relay.mission_tick()
        assert len(sent) == 1


class TestEndToEnd:
    def test_a_failing_target_reaches_telegram(self, tmp_path, monkeypatch):
        """Scheduler decides, relay formats, Telegram receives - no network."""
        store = _store(tmp_path)
        store.add("daily", "calc: 6*7", every_minutes=1)
        tick = MissionScheduler(store, manager_factory=_FailingManager).tick(NOW)

        relay = _load_relay(
            monkeypatch,
            HF_SPACE_URL="https://space.example",
            TELEGRAM_BOT_TOKEN="123:abc",
            TELEGRAM_ADMIN_ID="42",
            TELEGRAM_WEBHOOK_SECRET="s3cret",
        )
        sent: list[tuple[str, str]] = []
        monkeypatch.setattr(relay, "_post", lambda *a, **k: json.dumps(tick).encode())
        monkeypatch.setattr(
            relay, "_telegram_send", lambda chat, text: sent.append((chat, text)) or True
        )
        relay.mission_tick()

        assert len(sent) == 1
        assert 'Target "daily"' in sent[0][1]
        assert "calc: 6*7" in sent[0][1]
