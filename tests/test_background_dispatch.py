"""One allowed tick may hand the agent one bounded order - and nothing more.

The runner is deliberately limited to read-only probes, so the expensive work
(verify a model name, repair a live feed, fix a failing test) has to happen
outside the Space. Dispatch is how one allowed tick pays for that work: it parks
one instruction on the queue ``/do`` already uses. These tests pin every
guardrail, because an unguarded dispatcher would start an agent conversation
every ~20 minutes and bury the owner in pull requests.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.background.dispatch import (
    DEFAULT_INSTRUCTIONS,
    DispatchPolicy,
    WorkOrderDispatcher,
)
from genesis_protocol.background.runner import BackgroundRunner
from genesis_protocol.background.work import WorkItem


class Clock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now = self.now + timedelta(**kwargs)


@pytest.fixture()
def env(tmp_path):
    return {
        "queue": tmp_path / "telegram_task_queue.json",
        "ledger": tmp_path / "gluten_dispatch.json",
        "clock": Clock(datetime(2026, 12, 19, 6, 0, tzinfo=timezone.utc)),
    }


def make(env, **policy):
    policy.setdefault("enabled", True)
    return WorkOrderDispatcher(
        queue_path=str(env["queue"]),
        policy=DispatchPolicy(**policy),
        store_path=str(env["ledger"]),
        clock=env["clock"],
    )


def orders(env):
    if not env["queue"].exists():
        return []
    return json.loads(env["queue"].read_text())


# -- the happy path ---------------------------------------------------------
def test_an_allowed_tick_parks_one_order(env):
    outcome = make(env).maybe_dispatch()
    assert outcome["dispatched"] is True
    queued = orders(env)
    assert len(queued) == 1
    assert queued[0]["state"] == "queued"
    assert queued[0]["instruction"] == DEFAULT_INSTRUCTIONS[0].replace(
        "{date}", env["clock"]().date().isoformat())


def test_the_order_is_a_work_order_the_harness_already_understands(env):
    make(env).maybe_dispatch()
    order = orders(env)[0]
    assert set(order) >= {"id", "instruction", "state", "created"}
    assert order["id"].isdigit()


# -- guardrails: each one can only refuse -----------------------------------
def test_dispatch_is_off_unless_enabled(env):
    outcome = make(env, enabled=False).maybe_dispatch()
    assert outcome["dispatched"] is False
    assert "disabled" in outcome["reason"]
    assert orders(env) == []


def test_a_pending_order_blocks_a_second_one(env):
    env["queue"].write_text(json.dumps([{"id": "1", "state": "queued", "instruction": "x"}]))
    outcome = make(env).maybe_dispatch()
    assert outcome["dispatched"] is False
    assert "already pending" in outcome["reason"]
    assert len(orders(env)) == 1


def test_a_running_order_also_blocks(env):
    env["queue"].write_text(json.dumps([{"id": "1", "state": "running", "instruction": "x"}]))
    assert make(env).maybe_dispatch()["dispatched"] is False


def test_a_finished_order_does_not_block(env):
    env["queue"].write_text(json.dumps([{"id": "1", "state": "done", "instruction": "x"}]))
    assert make(env).maybe_dispatch()["dispatched"] is True


def test_the_cooldown_holds(env):
    dispatcher = make(env)
    assert dispatcher.maybe_dispatch()["dispatched"] is True
    # the order is consumed by the harness before the next tick
    env["queue"].write_text(json.dumps([{"id": "1", "state": "done"}]))
    env["clock"].advance(minutes=30)
    outcome = dispatcher.maybe_dispatch()
    assert outcome["dispatched"] is False
    assert "cooldown" in outcome["reason"]


def test_the_cooldown_expires(env):
    dispatcher = make(env)
    dispatcher.maybe_dispatch()
    env["queue"].write_text(json.dumps([{"id": "1", "state": "done"}]))
    env["clock"].advance(hours=2)
    assert dispatcher.maybe_dispatch()["dispatched"] is True


def test_the_daily_cap_holds(env):
    dispatcher = make(env, daily_cap=2, min_interval_s=0)
    for _ in range(2):
        assert dispatcher.maybe_dispatch()["dispatched"] is True
        env["queue"].write_text(json.dumps([]))
        env["clock"].advance(minutes=5)
    outcome = dispatcher.maybe_dispatch()
    assert outcome["dispatched"] is False
    assert "daily cap" in outcome["reason"]


def test_an_unreadable_queue_is_not_treated_as_empty(env):
    env["queue"].write_text("{ not json")
    outcome = make(env).maybe_dispatch()
    assert outcome["dispatched"] is False
    assert "unreadable" in outcome["reason"]


def test_an_unreadable_ledger_fails_closed(env):
    env["ledger"].write_text("{ not json")
    outcome = make(env).maybe_dispatch()
    assert outcome["dispatched"] is False
    assert "ledger" in outcome["reason"]


# -- rotation & dedupe ------------------------------------------------------
def test_the_rotation_advances_instead_of_repeating(env):
    dispatcher = make(env, min_interval_s=0)
    seen = []
    for _ in range(len(DEFAULT_INSTRUCTIONS)):
        assert dispatcher.maybe_dispatch()["dispatched"] is True
        seen.append(orders(env)[-1]["instruction"])
        env["queue"].write_text(json.dumps([]))
        env["clock"].advance(minutes=5)
    assert len(set(seen)) == len(DEFAULT_INSTRUCTIONS)


def test_every_instruction_used_recently_means_no_dispatch(env):
    dispatcher = make(env, min_interval_s=0)
    for _ in range(len(DEFAULT_INSTRUCTIONS)):
        dispatcher.maybe_dispatch()
        env["queue"].write_text(json.dumps([]))
    outcome = dispatcher.maybe_dispatch()
    assert outcome["dispatched"] is False
    assert "recently" in outcome["reason"]


def test_the_date_is_filled_in_so_the_order_works_on_today(env):
    dispatcher = make(env, min_interval_s=0, instructions=(DEFAULT_INSTRUCTIONS[1],))
    dispatcher.maybe_dispatch()
    assert "{date}" not in orders(env)[0]["instruction"]
    assert "2026-12-19" in orders(env)[0]["instruction"]


# -- every instruction leaves the controls alone ----------------------------
@pytest.mark.parametrize("instruction", DEFAULT_INSTRUCTIONS)
def test_each_instruction_forbids_touching_the_gate(instruction):
    for protected in (".github/", "scripts/self_improve.py", "scripts/patch_verification.py",
                      "scripts/hf_deploy.sh", "genesis_protocol/updates/"):
        assert protected in instruction


@pytest.mark.parametrize("instruction", DEFAULT_INSTRUCTIONS)
def test_each_instruction_allows_doing_nothing(instruction):
    assert "nothing to fix" in instruction


# -- the runner spends the permission, not the refusal ---------------------
def _runner(env, gate_allows, dispatcher):
    class Gate:
        governor = None

        def authorize(self, **kwargs):
            class Decision:
                allowed = gate_allows
                reason = "ok" if gate_allows else "memory at 93.0% >= minimal 90%"
            return Decision()

    class Source:
        jobs = [WorkItem(id="probe", kind="read_only", goal="probe", operation="read")]

        def next(self):
            return self.jobs[0]

        def execute(self, item):
            return {"success": True, "ok": True}

    class Kill:
        def is_engaged(self):
            return False

    return BackgroundRunner(gate=Gate(), kill_switch=Kill(), source=Source(), dispatcher=dispatcher)


def test_an_allowed_tick_dispatches(env):
    runner = _runner(env, True, make(env))
    runner.tick()
    assert len(orders(env)) == 1
    assert runner.status()["last_dispatch"]["dispatched"] is True


def test_a_refused_tick_does_not_dispatch(env):
    runner = _runner(env, False, make(env))
    result = runner.tick()
    assert result["refused"] is True
    assert orders(env) == []
    assert runner.status()["last_dispatch"] == {}


def test_a_dispatcher_error_does_not_fail_the_tick(env):
    class Broken:
        def maybe_dispatch(self):
            raise RuntimeError("boom")

        def status(self):
            return {}

    runner = _runner(env, True, Broken())
    result = runner.tick()
    assert result["ok"] is True
    assert runner.status()["last_dispatch"]["dispatched"] is False
