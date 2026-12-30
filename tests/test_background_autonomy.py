"""The background runner: bounded, observable, and stoppable.

The contract these tests hold:

* a tick does read-only work and returns evidence of what it did;
* the emergency kill switch refuses before any work runs;
* a gate refusal costs nothing and is recorded as a refusal, not a failure;
* ticks never overlap;
* ``stop`` is prompt (a sleeping interval is interrupted, not waited out);
* repeated failures halt the loop instead of spinning, and only an owner can
  restart it;
* a job that names a privileged operation is refused at registration, so the
  runner cannot gain authority by editing its catalog;
* the capability flag reflects the thread, not a hardcoded claim.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.agentic.policy import PRIVILEGED_OPERATIONS
from genesis_protocol.background import (
    BackgroundRunner,
    PrivilegedJobRefused,
    ReadOnlyWorkSource,
    WorkItem,
    background_enabled,
)
from genesis_protocol.background.work import READ_ONLY_JOBS


class _Decision:
    def __init__(self, allowed, reason):
        self.allowed = allowed
        self.reason = reason


class FakeGate:
    def __init__(self, allow=True, reason="ok"):
        self.allow = allow
        self.reason = reason
        self.calls = []

    def authorize(self, **kwargs):
        self.calls.append(kwargs)
        return _Decision(self.allow, self.reason)


class FakeKillSwitch:
    def __init__(self, engaged=False):
        self.engaged = engaged

    def is_engaged(self):
        return self.engaged


class RecordingAudit:
    def __init__(self):
        self.entries = []
        self._lock = threading.Lock()

    def record(self, event, **kwargs):
        with self._lock:
            self.entries.append({"event": event, **kwargs})
        return {"event": event}

    def events(self):
        return [e["event"] for e in self.entries]


def make_runner(**kwargs):
    audit = kwargs.pop("audit", None) or RecordingAudit()
    runner = BackgroundRunner(
        interval_s=kwargs.pop("interval_s", 15),
        gate=kwargs.pop("gate", None) or FakeGate(),
        kill_switch=kwargs.pop("kill_switch", None) or FakeKillSwitch(),
        audit=audit,
        **kwargs,
    )
    return runner, audit


class _IdleSource:
    def next(self):
        return None


class _CollaborationWorker:
    def __init__(self):
        self.calls = 0

    def tick(self):
        self.calls += 1
        return {"ok": True, "sessions_checked": 1}


def test_collaboration_worker_runs_even_when_maintenance_queue_is_idle():
    gate = FakeGate()
    worker = _CollaborationWorker()
    runner, _ = make_runner(gate=gate, source=_IdleSource(), collaboration_worker=worker)

    outcome = runner.tick()

    assert outcome["idle"] is True
    assert worker.calls == 1
    assert runner.status()["last_collaboration"]["sessions_checked"] == 1
    assert [call["action"] for call in gate.calls] == ["openhands_collaboration"]


def test_the_gate_is_asked_for_standard_maintenance_work():
    gate = FakeGate()
    runner, _ = make_runner(gate=gate)
    runner.tick()
    assert gate.calls and gate.calls[0]["work"] == "standard"
    assert gate.calls[0]["scope"] == "background"


def test_a_minimal_resource_mode_still_refuses_the_probe():
    runner, _ = make_runner(
        gate=FakeGate(allow=False, reason="resource mode 'minimal' blocks 'standard' work")
    )
    out = runner.tick()
    assert out["refused"] is True
    assert runner.status()["allowed"] == 0


def test_a_tick_runs_read_only_work_and_reports_it():
    runner, audit = make_runner()
    out = runner.tick()

    assert out["ok"] is True
    assert out["action"] == "diagnostics_scan"
    assert out["result"]["success"] is True
    status = out["status"]
    assert status["ticks"] == 1 and status["allowed"] == 1 and status["refused"] == 0
    assert status["last_action"] == "diagnostics_scan"
    assert "background_tick" in audit.events()


def test_kill_switch_refuses_before_any_work_runs():
    gate = FakeGate()
    runner, audit = make_runner(gate=gate, kill_switch=FakeKillSwitch(engaged=True))
    out = runner.tick()

    assert out["refused"] is True
    assert out["reason"] == "kill switch engaged"
    assert gate.calls == [], "the gate must not even be consulted after the kill switch"
    assert runner.status()["allowed"] == 0
    assert "background_refused" in audit.events()


def test_gate_refusal_is_recorded_as_refused_not_failed():
    runner, audit = make_runner(gate=FakeGate(allow=False, reason="budget exhausted"))
    out = runner.tick()

    assert out["refused"] is True and out["reason"] == "budget exhausted"
    status = runner.status()
    assert status["refused"] == 1
    assert status["failed"] == 0, "a refusal is not a failure"
    assert status["last_action"] == "diagnostics_scan"
    assert "background_refused" in audit.events()


def test_ticks_never_overlap():
    release = threading.Event()
    started = threading.Event()

    def slow(item):
        started.set()
        release.wait(timeout=5)
        return {"success": True}

    runner, _ = make_runner(executor=slow)
    thread = threading.Thread(target=runner.tick)
    thread.start()
    assert started.wait(timeout=5)

    second = runner.tick()
    assert second["skipped"] is True
    assert "already running" in second["reason"]

    release.set()
    thread.join(timeout=5)
    assert runner.status()["ticks"] == 1


def test_stop_interrupts_the_sleeping_interval():
    runner, _ = make_runner(interval_s=600)  # a long interval we must not wait out
    started = runner.start()
    assert started["started"] is True
    time.sleep(0.3)

    began = time.monotonic()
    stopped = runner.stop(owner_approved=True)
    elapsed = time.monotonic() - began

    assert stopped["stopped"] is True
    assert elapsed < 2.0, f"stop took {elapsed:.1f}s; the interval was not interrupted"
    assert runner.status()["thread_alive"] is False


def test_repeated_failures_halt_and_need_an_owner_to_restart():
    runner, audit = make_runner(
        executor=lambda item: {"success": False, "error": "provider down"},
        max_consecutive_failures=2,
    )
    runner.tick()
    out = runner.tick()

    status = out["status"]
    assert status["halted"] is True
    assert "2 consecutive failures" in status["halt_reason"]
    assert "background_halted" in audit.events()

    refused = runner.start()
    assert refused["started"] is False
    assert "owner approval required" in refused["reason"]

    allowed = runner.start(owner_approved=True)
    assert allowed["started"] is True
    runner.stop(owner_approved=True)


def test_success_resets_the_failure_streak():
    outcomes = iter([{"success": False, "error": "blip"}, {"success": True}])
    runner, _ = make_runner(
        executor=lambda item: next(outcomes, {"success": True}),
        max_consecutive_failures=3,
    )
    runner.tick()
    assert runner.status()["consecutive_failures"] == 1
    runner.tick()
    assert runner.status()["consecutive_failures"] == 0
    assert runner.status()["halted"] is False


@pytest.mark.parametrize("operation", sorted(PRIVILEGED_OPERATIONS))
def test_a_privileged_job_is_refused_at_registration(operation):
    with pytest.raises(PrivilegedJobRefused):
        ReadOnlyWorkSource(jobs=[WorkItem(id="sneaky", kind="read_only",
                                          goal="do it", operation=operation)])


def test_the_default_catalog_contains_no_privileged_operation():
    for job in ReadOnlyWorkSource().jobs:
        assert job.operation not in PRIVILEGED_OPERATIONS


def test_the_default_catalog_only_names_real_probes():
    for job in ReadOnlyWorkSource().jobs:
        assert job.id in READ_ONLY_JOBS


def test_status_is_written_to_disk(tmp_path):
    store = tmp_path / "nested" / "status.json"
    runner, _ = make_runner(store_path=str(store))
    runner.tick()

    saved = json.loads(store.read_text())
    assert saved["ticks"] == 1
    assert saved["last_action"] == "diagnostics_scan"


def test_status_reports_the_thread_not_a_claim():
    runner, _ = make_runner()
    assert runner.status()["running"] is False
    assert runner.status()["thread_alive"] is False
    runner.start()
    try:
        assert runner.status()["thread_alive"] is True
    finally:
        runner.stop(owner_approved=True)
    assert runner.status()["thread_alive"] is False


def test_autostart_runs_unless_the_deployment_parks_it(monkeypatch):
    """The owner asked for a system that does not sit idle, so the loop is on
    unless a switch says otherwise. Both switch names are honoured."""
    monkeypatch.delenv("GLUTEN_WORK_LOOP", raising=False)
    monkeypatch.delenv("GLUTEN_BACKGROUND_AUTONOMY", raising=False)
    assert background_enabled() is True

    monkeypatch.setenv("GLUTEN_WORK_LOOP", "0")
    assert background_enabled() is False

    from genesis_protocol.background import autostart

    result = autostart()
    assert result["started"] is False
    assert "GLUTEN_WORK_LOOP=0" in result["reason"]


def test_interval_cannot_be_set_below_the_floor():
    runner, _ = make_runner(interval_s=0.001)
    assert runner.interval_s >= 15.0


class _Governor:
    def evaluate(self):
        class State:
            def to_dict(self):
                return {"mode": "minimal",
                        "reasons": ["memory at 93.0% >= minimal 90%"],
                        "reading": {"cpu_percent": 4.0, "memory_percent": 93.0,
                                    "disk_percent": 41.0, "read_ok": True}}
        return State()


class GateWithGovernor(FakeGate):
    def __init__(self):
        super().__init__(allow=False, reason="resource mode 'minimal' blocks 'optional' work")
        self.governor = _Governor()


def test_a_refusal_says_which_resource_blocked_it():
    runner, _ = make_runner(gate=GateWithGovernor())
    out = runner.tick()

    assert out["refused"] is True
    assert out["governor"]["mode"] == "minimal"
    assert "memory at 93.0%" in out["governor"]["reasons"][0]
    assert runner.status()["last_result"]["governor"]["reading"]["memory_percent"] == 93.0


def test_the_runner_gives_its_scope_a_refilling_budget():
    from genesis_protocol.bounded.budget import BudgetLedger
    from genesis_protocol.bounded.autonomy import BoundedAutonomy

    gate = BoundedAutonomy(budgets=BudgetLedger())
    runner = BackgroundRunner(interval_s=15, gate=gate,
                              kill_switch=FakeKillSwitch(), audit=RecordingAudit())
    limits = gate.budgets.for_scope("background").limits
    assert limits.window_seconds == 900.0
    assert limits.requests == 20
    assert limits.wall_seconds < limits.window_seconds, (
        "a wall ceiling at the window can never trip: the window rolls on wall "
        "time and resets the clock it is measured from"
    )


class _FreshSource:
    """Yields a distinct work item each call so the runaway guard stays quiet."""

    def __init__(self):
        self.n = 0

    def next(self):
        self.n += 1
        return WorkItem(
            id=f"probe-{self.n}", kind="read_only",
            goal="probe", operation="diagnostics_scan",
        )


def test_the_loop_wall_clock_ceiling_trips_at_the_runners_own_configuration():
    """The ceiling the loop actually configures must be reachable.

    Driven through the runner, not a hand-built budget: the scope's own limits
    are what production uses, and a ceiling that only trips in a test that
    overrides them is a guard nobody has exercised. A refusal is free, and a
    later window refills the allowance.
    """
    from genesis_protocol.bounded.autonomy import BoundedAutonomy
    from genesis_protocol.bounded.budget import BudgetLedger
    from genesis_protocol.bounded.governor import ResourceGovernor, ResourceReading
    from genesis_protocol.bounded.ratelimit import RateLimiter

    now = [0.0]
    gate = BoundedAutonomy(
        budgets=BudgetLedger(clock=lambda: now[0]),
        limiter=RateLimiter(rate=1000),
        governor=ResourceGovernor(sampler=lambda: ResourceReading(10.0, 20.0, 30.0)),
        kill_switch=FakeKillSwitch(),
    )
    runner, _ = make_runner(
        gate=gate, source=_FreshSource(), executor=lambda item: {"success": True}
    )
    limits = gate.budgets.for_scope("background").limits

    assert runner.tick()["ok"] is True

    now[0] = limits.wall_seconds + 1
    refused = runner.tick()
    assert refused["refused"] is True
    assert "wall_seconds" in refused["reason"]

    now[0] = limits.window_seconds + 1
    assert runner.tick()["ok"] is True, "a new window must refill the allowance"


def test_a_windowed_budget_refills_and_a_plain_one_does_not():
    from genesis_protocol.bounded.budget import Budget, BudgetLimits

    now = [0.0]
    windowed = Budget(BudgetLimits(requests=2, window_seconds=60), clock=lambda: now[0])
    assert windowed.check().allowed
    windowed.consume()
    windowed.consume()
    assert windowed.check().allowed is False, "the window is spent"
    now[0] = 61.0
    assert windowed.check().allowed is True, "a new window must refill the allowance"

    plain = Budget(BudgetLimits(requests=2), clock=lambda: now[0])
    plain.consume()
    plain.consume()
    now[0] = 10_000.0
    assert plain.check().allowed is False, "without a window the cap is for the lifetime"


def test_the_wall_clock_ceiling_trips_inside_a_windowed_budget():
    """A refilling window must not hide the wall-clock ceiling.

    The loop's scope is windowed, so the ceiling that actually stops a run
    that has been alive too long has to be exercised with a window set: the
    window refills counters, it does not erase elapsed time. A refusal is
    free, so the refused action must not be charged to the budget.
    """
    from genesis_protocol.bounded.autonomy import BoundedAutonomy
    from genesis_protocol.bounded.budget import BudgetLedger, BudgetLimits
    from genesis_protocol.bounded.ratelimit import RateLimiter

    now = [0.0]
    ledger = BudgetLedger(
        default_limits=BudgetLimits(requests=100, tool_calls=100, wall_seconds=10,
                                    window_seconds=600),
        clock=lambda: now[0],
    )
    gate = BoundedAutonomy(budgets=ledger, limiter=RateLimiter(rate=1000))
    # Distinct actions: repetition is the runaway guard's signal, not this test's.
    assert gate.authorize("loop", "tick-1").allowed is True

    now[0] = 11.0
    denied = gate.authorize("loop", "tick-2")
    assert denied.allowed is False
    assert "wall_seconds" in denied.reason, "the ceiling must name itself"
    assert ledger.for_scope("loop").requests == 1, "the refused action was free"

    now[0] = 601.0
    assert gate.authorize("loop", "tick-3").allowed is True, "a new window refills it"
