"""Contract tests for bounded cost-aware autonomy (V7 P8).

Covers the requirement set: budgets, rate limits, runaway detection, bounded
failover, degraded modes, and the single gate that enforces them - plus the
safety invariants (fail closed, refused-is-free, no unbounded retry).
"""
from __future__ import annotations

import ast
import inspect
import threading

import pytest

from genesis_protocol.bounded import (
    BoundedAutonomy,
    Budget,
    BudgetCheck,
    BudgetExceeded,
    BudgetLedger,
    BudgetLimits,
    FailoverChain,
    GovernorState,
    LocalKillSwitch,
    RateDecision,
    RateLimiter,
    ResourceGovernor,
    ResourceReading,
    RunawayGuard,
    Thresholds,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class Clock:
    def __init__(self, t: float = 0.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


def _governor(cpu=10.0, mem=20.0, disk=30.0, thresholds=None):
    reading = ResourceReading(cpu, mem, disk)
    return ResourceGovernor(sampler=lambda: reading, thresholds=thresholds)


def _autonomy(**kw):
    # P8 must not require P6 to run: the gate falls back to a local, fail-closed
    # switch when the canonical one is absent. Tests inject the same fallback so
    # they are hermetic and independent of the P6 branch.
    kw.setdefault("kill_switch", LocalKillSwitch())
    kw.setdefault("governor", _governor())
    return BoundedAutonomy(**kw)


# ---------------------------------------------------------------------------
# 1. Budgets
# ---------------------------------------------------------------------------

class TestBudget:
    def test_within_budget_consumes(self):
        b = Budget(BudgetLimits(cost_usd=1.0, tokens=100, requests=10, tool_calls=5, wall_seconds=100))
        b.consume(cost_usd=0.25, tokens=10, tool_calls=1)
        assert b.cost_usd == 0.25 and b.tokens == 10 and b.requests == 1 and b.tool_calls == 1

    def test_over_budget_raises_and_does_not_consume(self):
        b = Budget(BudgetLimits(cost_usd=0.10, tokens=10, requests=1, tool_calls=1, wall_seconds=100))
        with pytest.raises(BudgetExceeded):
            b.consume(cost_usd=0.50)
        assert b.cost_usd == 0.0  # refused is free

    def test_zero_limit_means_no_allowance(self):
        b = Budget(BudgetLimits(cost_usd=0.0, tokens=0, requests=0, tool_calls=0, wall_seconds=0))
        assert b.check().allowed is False

    def test_wall_clock_limit(self):
        clock = Clock()
        b = Budget(BudgetLimits(cost_usd=1, tokens=1, requests=1, tool_calls=1, wall_seconds=10), clock=clock)
        assert b.check().allowed is True
        clock.advance(11)
        check = b.check()
        assert check.allowed is False and "wall_seconds" in check.exceeded
        with pytest.raises(BudgetExceeded):
            b.consume()

    def test_ledger_fail_closed_default(self):
        ledger = BudgetLedger(default_limits=BudgetLimits(cost_usd=0.5))
        assert ledger.for_scope("never-seen").limits.cost_usd == 0.5

    def test_ledger_configure_and_reset(self):
        ledger = BudgetLedger()
        ledger.configure("agent", BudgetLimits(cost_usd=2.0))
        assert ledger.for_scope("agent").limits.cost_usd == 2.0
        ledger.for_scope("agent").consume(cost_usd=1.0)
        ledger.reset("agent")
        assert ledger.for_scope("agent").cost_usd == 0.0

    def test_concurrent_consume_is_atomic(self):
        b = Budget(BudgetLimits(cost_usd=100.0, tokens=10_000, requests=1000, tool_calls=1000, wall_seconds=1000))
        errors = []

        def worker():
            try:
                for _ in range(50):
                    b.consume(cost_usd=0.01)
            except BudgetExceeded as exc:  # pragma: no cover - not expected here
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert b.cost_usd == pytest.approx(8 * 50 * 0.01)


# ---------------------------------------------------------------------------
# 2. Rate limiting
# ---------------------------------------------------------------------------

class TestRateLimiter:
    def test_allows_up_to_rate_then_blocks(self):
        clock = Clock()
        rl = RateLimiter(rate=3, window_seconds=60, clock=clock)
        assert all(rl.allow("k").allowed for _ in range(3))
        denied = rl.allow("k")
        assert denied.allowed is False and denied.retry_after_seconds > 0

    def test_window_slides(self):
        clock = Clock()
        rl = RateLimiter(rate=2, window_seconds=10, clock=clock)
        rl.allow("k")
        rl.allow("k")
        assert rl.allow("k").allowed is False
        clock.advance(11)
        assert rl.allow("k").allowed is True

    def test_keys_are_independent(self):
        rl = RateLimiter(rate=1)
        assert rl.allow("a").allowed is True
        assert rl.allow("b").allowed is True
        assert rl.allow("a").allowed is False

    def test_zero_rate_denies_everything(self):
        rl = RateLimiter(rate=0)
        assert rl.allow("k").allowed is False

    def test_check_does_not_consume(self):
        rl = RateLimiter(rate=1)
        assert rl.check("k").allowed is True
        assert rl.check("k").allowed is True  # still allowed, nothing consumed
        assert rl.allow("k").allowed is True
        assert rl.check("k").allowed is False


# ---------------------------------------------------------------------------
# 3. Runaway detection
# ---------------------------------------------------------------------------

class TestRunawayGuard:
    def test_repetition_detected(self):
        g = RunawayGuard(max_repeats=3)
        assert g.record("retry", "same") is None
        assert g.record("retry", "same") is None
        finding = g.record("retry", "same")
        assert finding is not None and finding.kind == "repetition"

    def test_distinct_actions_not_flagged(self):
        g = RunawayGuard(max_repeats=3)
        for i in range(10):
            assert g.record(f"action{i}") is None

    def test_cycle_detected(self):
        g = RunawayGuard(cycle_len=2)
        assert g.record("A") is None
        assert g.record("B") is None
        assert g.record("A") is None
        finding = g.record("B")
        assert finding is not None and finding.kind == "cycle"

    def test_no_progress_detected(self):
        g = RunawayGuard(max_same_progress=3)
        assert g.record("a", progress="p") is None
        assert g.record("b", progress="p") is None
        # the max_same_progress-th identical marker is the flag
        finding = g.record("c", progress="p")
        assert finding is not None and finding.kind == "no_progress"

    def test_progress_clears_no_progress(self):
        g = RunawayGuard(max_same_progress=3)
        g.record("a", progress="p")
        g.record("b", progress="p")
        g.record("c", progress="q")
        assert g.record("d", progress="r") is None

    def test_reset_clears_window(self):
        g = RunawayGuard(max_repeats=3)
        g.record("x", "s")
        g.record("x", "s")
        g.reset()
        assert g.record("x", "s") is None


# ---------------------------------------------------------------------------
# 4. Bounded failover
# ---------------------------------------------------------------------------

class TestFailover:
    def test_next_candidate_preserves_order(self):
        fc = FailoverChain()
        fc.add("a", "p1")
        fc.add("b", "p2")
        assert fc.next_candidate().name == "a"

    def test_unhealthy_candidate_is_skipped(self):
        fc = FailoverChain(failure_threshold=2, cooldown_seconds=100, clock=Clock())
        fc.add("a", "p1")
        fc.add("b", "p2")
        fc.report("a", False)
        fc.report("a", False)
        assert fc.next_candidate().name == "b"

    def test_cooldown_expires(self):
        clock = Clock()
        fc = FailoverChain(failure_threshold=1, cooldown_seconds=30, clock=clock)
        fc.add("a", "p1")
        fc.add("b", "p2")
        fc.report("a", False)
        assert fc.next_candidate().name == "b"
        clock.advance(31)
        assert fc.next_candidate().name == "a"

    def test_success_clears_failures(self):
        fc = FailoverChain(failure_threshold=3, clock=Clock())
        c = fc.add("a", "p1")
        fc.report("a", False)
        fc.report("a", False)
        fc.report("a", True)
        assert c.failures == 0 and c.healthy is True

    def test_plan_is_bounded(self):
        fc = FailoverChain(max_attempts=2)
        for name in "abcde":
            fc.add(name, name)
        assert [c.name for c in fc.plan()] == ["a", "b"]

    def test_no_healthy_candidate_returns_none(self):
        fc = FailoverChain(failure_threshold=1, cooldown_seconds=100, clock=Clock())
        fc.add("a", "p1")
        fc.report("a", False)
        assert fc.next_candidate() is None

    def test_unknown_candidate_report_raises(self):
        fc = FailoverChain()
        with pytest.raises(KeyError):
            fc.report("nope", False)


# ---------------------------------------------------------------------------
# 5. Resource governor / degraded modes
# ---------------------------------------------------------------------------

class TestGovernor:
    def test_normal_when_healthy(self):
        assert _governor(10, 20, 30).evaluate().mode == "normal"

    def test_strictest_breach_wins(self):
        # cpu halts, memory only reduced -> halted wins
        state = _governor(99, 80, 10).evaluate()
        assert state.mode == "halted"

    def test_each_mode(self):
        t = Thresholds()
        assert _governor(t.reduced_cpu + 1, 0, 0).evaluate().mode == "reduced"
        assert _governor(t.minimal_cpu + 1, 0, 0).evaluate().mode == "minimal"
        assert _governor(t.halted_cpu + 0.5, 0, 0).evaluate().mode == "halted"

    def test_failed_reading_fails_toward_caution(self):
        gov = ResourceGovernor(sampler=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        assert gov.evaluate().mode == "reduced"

    def test_permits_matrix(self):
        assert ResourceGovernor.permits("halted", "essential") is True
        assert ResourceGovernor.permits("halted", "standard") is False
        assert ResourceGovernor.permits("reduced", "standard") is True
        assert ResourceGovernor.permits("reduced", "optional") is False
        assert ResourceGovernor.permits("normal", "optional") is True
        assert ResourceGovernor.permits("normal", "unknown-kind") is False
        # An unrecognised mode is treated as the strictest, never as "normal".
        assert ResourceGovernor.permits("bogus", "standard") is False
        assert ResourceGovernor.permits("bogus", "optional") is False
        assert ResourceGovernor.permits("bogus", "essential") is True

    def test_unknown_governor_mode_refuses_standard_work_at_the_gate(self):
        # A governor that reports a mode the gate does not recognise must not be
        # read as "normal": the gate has to refuse standard work (fail closed).
        class OddGovernor:
            def evaluate(self):
                return GovernorState(mode="bogus", reasons=["unexpected"], reading={})

            @staticmethod
            def permits(mode, work):
                return ResourceGovernor.permits(mode, work)

        auto = _autonomy(governor=OddGovernor(), limiter=RateLimiter(rate=1000))
        denied = auto.authorize("a", "x", work="standard")
        assert denied.allowed is False and "resource mode" in denied.reason


# ---------------------------------------------------------------------------
# 6. The gate
# ---------------------------------------------------------------------------

class TestBoundedAutonomyGate:
    def test_allows_within_bounds(self):
        auto = _autonomy()
        decision = auto.authorize("a", "chat", cost_usd=0.01, tokens=10)
        assert decision.allowed is True and decision.mode == "normal"

    def test_kill_switch_blocks(self):
        ks = LocalKillSwitch()
        ks.engage("incident")
        auto = _autonomy(kill_switch=ks)
        decision = auto.authorize("a", "chat")
        assert decision.allowed is False and "kill switch" in decision.reason

    def test_budget_blocks_and_is_free(self):
        ledger = BudgetLedger(default_limits=BudgetLimits(cost_usd=0.10, tokens=1000, requests=100,
                                                          tool_calls=100, wall_seconds=1000))
        auto = _autonomy(budgets=ledger, limiter=RateLimiter(rate=1000))
        auto.authorize("a", "chat", signature="1", cost_usd=0.08)
        denied = auto.authorize("a", "chat", signature="2", cost_usd=0.08)
        assert denied.allowed is False and "budget exceeded" in denied.reason
        assert ledger.for_scope("a").cost_usd == pytest.approx(0.08)  # refusal cost nothing

    def test_wall_clock_ceiling_blocks_the_gate(self):
        clock = Clock()
        ledger = BudgetLedger(
            default_limits=BudgetLimits(cost_usd=1, tokens=1000, requests=100,
                                        tool_calls=100, wall_seconds=10),
            clock=clock,
        )
        auto = _autonomy(budgets=ledger, limiter=RateLimiter(rate=1000))
        assert auto.authorize("a", "first").allowed is True
        clock.advance(11)
        denied = auto.authorize("a", "second")
        assert denied.allowed is False and "wall_seconds" in denied.reason
        assert ledger.for_scope("a").requests == 1  # the refused action was free

    def test_rate_limit_blocks(self):
        auto = _autonomy(limiter=RateLimiter(rate=2, window_seconds=60))
        assert auto.authorize("a", "x").allowed is True
        assert auto.authorize("a", "y").allowed is True
        denied = auto.authorize("a", "z")
        assert denied.allowed is False and "rate limit" in denied.reason

    def test_refused_action_does_not_consume_rate(self):
        auto = _autonomy(limiter=RateLimiter(rate=1, window_seconds=60),
                         budgets=BudgetLedger(default_limits=BudgetLimits(cost_usd=0.0)))
        # budget refuses (zero cost allowance); the rate slot must remain free
        assert auto.authorize("a", "x", cost_usd=0.01).allowed is False
        assert auto.limiter.check("a").remaining == 1

    def test_runaway_blocks(self):
        auto = _autonomy(limiter=RateLimiter(rate=1000))
        for i in range(2):
            assert auto.authorize("a", "loop", signature="same").allowed is True
        denied = auto.authorize("a", "loop", signature="same")
        assert denied.allowed is False and "runaway" in denied.reason and denied.runaway["kind"] == "repetition"

    def test_gate_precedence_is_ordered_and_fail_closed(self):
        # With every gate failing at once, the earliest one in the documented
        # order must decide - not whichever happens to be evaluated last.
        ks = LocalKillSwitch()
        ks.engage("incident")
        auto = _autonomy(
            kill_switch=ks,
            governor=_governor(99, 99, 99),   # halted: blocks standard work
            limiter=RateLimiter(rate=0),      # denies everything
            budgets=BudgetLedger(default_limits=BudgetLimits(cost_usd=0.0)),
        )
        assert "kill switch" in auto.authorize("a", "x").reason

        ks.disengage(owner_approved=True, actor="owner")
        assert "resource mode" in auto.authorize("a", "x").reason

        auto.governor = _governor(10, 20, 30)
        assert "rate limit" in auto.authorize("a", "x").reason

        # Runaway is checked before the budget: a repeated step is reported as
        # runaway even though the request budget is also exhausted on that call.
        auto = _autonomy(
            limiter=RateLimiter(rate=1000),
            budgets=BudgetLedger(default_limits=BudgetLimits(
                requests=2, cost_usd=10.0, tokens=1000, tool_calls=100, wall_seconds=1000)),
        )
        assert auto.authorize("a", "loop", signature="same").allowed is True
        assert auto.authorize("a", "loop", signature="same").allowed is True
        denied = auto.authorize("a", "loop", signature="same")
        assert denied.allowed is False and "runaway" in denied.reason

    def test_decision_names_the_gate_that_refused_in_documented_order(self):
        # Precedence is asserted against GATE_ORDER, not against reason text, so
        # a reordered gate fails here even if every message stays the same.
        from genesis_protocol.bounded.autonomy import GATE_ORDER

        assert GATE_ORDER[:5] == ("kill_switch", "governor", "rate_limit", "runaway", "budget")

        def gate_of(auto, **kwargs):
            return auto.authorize("a", "x", **kwargs).gate

        ks = LocalKillSwitch()
        ks.engage("incident")
        assert gate_of(_autonomy(kill_switch=ks)) == "kill_switch"

        assert gate_of(_autonomy(governor=_governor(99, 99, 99))) == "governor"
        assert gate_of(_autonomy(limiter=RateLimiter(rate=0))) == "rate_limit"

        runaway = _autonomy(limiter=RateLimiter(rate=1000))
        for _ in range(2):
            assert runaway.authorize("a", "loop", signature="same").allowed is True
        assert runaway.authorize("a", "loop", signature="same").gate == "runaway"

        broke = _autonomy(budgets=BudgetLedger(default_limits=BudgetLimits(cost_usd=0.0)))
        assert gate_of(broke, cost_usd=1.0) == "budget"

        # An allowed action names no gate, and every refusal names one.
        ok = _autonomy(limiter=RateLimiter(rate=1000))
        assert ok.authorize("a", "x").gate == ""

    def test_every_failing_gate_reports_the_earliest_one(self):
        # With all five gates failing at once, the first entry of GATE_ORDER wins.
        from genesis_protocol.bounded.autonomy import GATE_ORDER

        ks = LocalKillSwitch()
        ks.engage("incident")
        auto = _autonomy(
            kill_switch=ks,
            governor=_governor(99, 99, 99),
            limiter=RateLimiter(rate=0),
            budgets=BudgetLedger(default_limits=BudgetLimits(cost_usd=0.0)),
        )
        assert GATE_ORDER.index(auto.authorize("a", "x").gate) == 0

        ks.disengage(owner_approved=True, actor="owner")
        assert GATE_ORDER.index(auto.authorize("a", "x").gate) == 1

        auto.governor = _governor(10, 20, 30)
        assert GATE_ORDER.index(auto.authorize("a", "x").gate) == 2

    def test_unreadable_gates_keep_the_documented_precedence(self):
        # A gate that cannot be read must refuse, and it must not hand the
        # decision to a later gate that also fails. Each scenario breaks one
        # gate and makes a later one refuse; the earlier gate must win.
        class BrokenSwitch:
            def is_engaged(self):
                raise OSError("kill switch unreadable")

        class BrokenGovernor:
            def evaluate(self):
                raise OSError("resource snapshot unreadable")

        class BrokenLimiter:
            def check(self, scope):
                raise OSError("rate state unreadable")

        class BrokenGuard:
            def record(self, action, signature, progress):
                raise OSError("guard state unreadable")

        zero_budget = BudgetLedger(default_limits=BudgetLimits(cost_usd=0.0))

        # unreadable kill switch outranks a governor that would also refuse
        auto = _autonomy(kill_switch=BrokenSwitch(), governor=_governor(99, 99, 99),
                         limiter=RateLimiter(rate=0), budgets=zero_budget)
        assert "kill switch" in auto.authorize("a", "x").reason

        # unreadable governor outranks a rate limiter that would also refuse
        auto = _autonomy(governor=BrokenGovernor(), limiter=RateLimiter(rate=0),
                         budgets=zero_budget)
        assert "resource mode unavailable" in auto.authorize("a", "x").reason

        # unreadable rate limiter outranks a budget that would also refuse
        auto = _autonomy(limiter=BrokenLimiter(), budgets=zero_budget)
        assert "rate limiter unavailable" in auto.authorize("a", "x").reason

        # unreadable runaway guard outranks a budget that would also refuse
        auto = _autonomy(limiter=RateLimiter(rate=1000), budgets=zero_budget)
        auto._guards["a"] = BrokenGuard()
        assert "runaway guard unavailable" in auto.authorize("a", "x").reason

        # no refusal consumed anything (a refused action is free)
        assert zero_budget.for_scope("a").requests == 0

    def test_unreadable_kill_switch_fails_closed(self):
        # The emergency stop is the highest-precedence gate: if its state cannot
        # be read, the gate must refuse rather than crash or let work through.
        class BrokenSwitch:
            def is_engaged(self):
                raise OSError("state unreadable")

        ledger = BudgetLedger(default_limits=BudgetLimits())
        auto = _autonomy(kill_switch=BrokenSwitch(), budgets=ledger)
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "kill switch" in denied.reason
        assert ledger.for_scope("a").requests == 0  # refused before any consumption

    def test_unreadable_governor_fails_closed(self):
        # The resource gate reads external state; if that read raises, work must
        # be refused - not crash the gate and not slip through to later gates.
        class BrokenGovernor:
            def evaluate(self):
                raise OSError("resource snapshot unreadable")

        ledger = BudgetLedger(default_limits=BudgetLimits())
        auto = _autonomy(governor=BrokenGovernor(), budgets=ledger,
                         limiter=RateLimiter(rate=1000))
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "resource mode unavailable" in denied.reason
        assert ledger.for_scope("a").requests == 0  # refused before any consumption

    def test_unknown_kill_switch_state_fails_closed(self):
        # A broken adapter may return None instead of raising. Unknown is not
        # proof that the emergency stop is clear.
        class UnknownSwitch:
            def is_engaged(self):
                return None

        ledger = BudgetLedger(default_limits=BudgetLimits())
        auto = _autonomy(kill_switch=UnknownSwitch(), budgets=ledger)
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "kill switch" in denied.reason
        assert ledger.for_scope("a").requests == 0

    def test_unreadable_rate_limiter_fails_closed(self):
        # A limiter that cannot answer must refuse the action, not raise past
        # the gate and not fall through to the budget.
        class BrokenLimiter:
            def check(self, scope):
                raise OSError("rate state unreadable")

        ledger = BudgetLedger(default_limits=BudgetLimits())
        auto = _autonomy(limiter=BrokenLimiter(), budgets=ledger)
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "rate limiter unavailable" in denied.reason
        assert ledger.for_scope("a").requests == 0

    def test_unreadable_runaway_guard_fails_closed(self):
        class BrokenGuard:
            def record(self, action, signature, progress):
                raise OSError("guard state unreadable")

        ledger = BudgetLedger(default_limits=BudgetLimits())
        auto = _autonomy(limiter=RateLimiter(rate=1000), budgets=ledger)
        auto._guards["a"] = BrokenGuard()
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "runaway guard unavailable" in denied.reason
        assert ledger.for_scope("a").requests == 0

    def test_malformed_runaway_finding_refuses_instead_of_raising(self):
        # A guard that returns something unreadable is as unusable as one that
        # raises: the gate must refuse, not let the formatting raise past it.
        class MalformedFinding:
            def to_dict(self):
                raise OSError("finding unreadable")

        class MalformedGuard:
            def record(self, action, signature, progress):
                return MalformedFinding()

        ledger = BudgetLedger(default_limits=BudgetLimits())
        auto = _autonomy(limiter=RateLimiter(rate=1000), budgets=ledger)
        auto._guards["a"] = MalformedGuard()
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "runaway guard unavailable" in denied.reason
        assert ledger.for_scope("a").requests == 0  # refused before any consumption

    def test_unreadable_remaining_does_not_raise_after_allow(self):
        # Every gate passed and the budget was charged; an unreadable report
        # must not turn an allowed action into an exception.
        class OddBudget:
            def check(self, **kw):
                return BudgetCheck(True, "ok", [], {"requests": 0})

            def consume(self, **kw):
                return None

            def remaining(self):
                raise OSError("remaining unreadable")

        class Ledger:
            def for_scope(self, scope):
                return OddBudget()

        auto = _autonomy(limiter=RateLimiter(rate=1000), budgets=Ledger())
        decision = auto.authorize("a", "x")
        assert decision.allowed is True and decision.remaining == {}

    def test_unreadable_budget_fails_closed(self):
        class BrokenLedger:
            def for_scope(self, scope):
                raise OSError("ledger unreadable")

        auto = _autonomy(limiter=RateLimiter(rate=1000), budgets=BrokenLedger())
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "budget unavailable" in denied.reason

    def test_unreadable_budget_does_not_consume_rate(self):
        # The rate hit is only recorded after every gate passes, so a budget
        # refusal must leave the limiter untouched.
        limiter = RateLimiter(rate=1)

        class BrokenLedger:
            def for_scope(self, scope):
                raise OSError("ledger unreadable")

        auto = _autonomy(limiter=limiter, budgets=BrokenLedger())
        assert auto.authorize("a", "x").allowed is False
        auto.budgets = BudgetLedger(default_limits=BudgetLimits())
        assert auto.authorize("a", "x").allowed is True

    def test_unwritable_budget_fails_closed_without_consuming_rate(self):
        # The ledger can answer check() but raises while consuming. That must
        # refuse like any other unreadable budget - not raise past the gate, and
        # not record a rate hit for work that did not run.
        limiter = RateLimiter(rate=1)

        class UnwritableBudget:
            def check(self, **kw):
                return BudgetCheck(True, "ok", [], {"requests": 1})

            def consume(self, **kw):
                raise OSError("ledger write failed")

            def remaining(self):
                return {"requests": 1}

        class Ledger:
            def for_scope(self, scope):
                return UnwritableBudget()

        auto = _autonomy(limiter=limiter, budgets=Ledger())
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "budget unavailable" in denied.reason
        assert limiter.check("a").remaining == 1

    def test_unrecordable_rate_hit_fails_closed(self):
        # Every gate passed, but the rate hit cannot be recorded. Proceeding
        # would run uncounted work, so the gate must refuse it.
        class UnrecordableLimiter:
            def check(self, scope):
                return RateDecision(True, 0.0, 1, "ok")

            def allow(self, scope, consume=True):
                raise OSError("rate state unwritable")

        auto = _autonomy(limiter=UnrecordableLimiter())
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "rate limiter unavailable" in denied.reason

    def test_rate_hit_lost_to_a_race_fails_closed(self):
        # Step 3 checks the window and step 5 records the hit. Between them the
        # budget is charged, so another caller can take the last slot. A limiter
        # that answers not-allowed at record time must refuse: an unrecorded hit
        # is uncounted work, not permission.
        class RacingLimiter:
            def check(self, scope):
                return RateDecision(True, 0.0, 1, "ok")

            def allow(self, scope, consume=True):
                return RateDecision(False, 1.0, 0, "rate limit reached for 'a'")

        auto = _autonomy(limiter=RacingLimiter())
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and "rate limit" in denied.reason

        # A limiter that answers nothing readable is equally unusable.
        class SilentLimiter(RacingLimiter):
            def allow(self, scope, consume=True):
                return None

        denied = _autonomy(limiter=SilentLimiter()).authorize("a", "x")
        assert denied.allowed is False and "rate limit" in denied.reason

    def test_a_refusal_at_the_record_gate_gives_back_the_budget(self):
        # The budget is charged before the rate hit is recorded, so a refusal at
        # that last gate must refund it: the documented invariant is that a
        # refused action is free. Without the refund the work never ran yet the
        # scope loses its allowance - the refusal costs the same as the work.
        class UnrecordableLimiter:
            def check(self, scope):
                return RateDecision(True, 0.0, 1, "ok")

            def allow(self, scope, consume=True):
                raise OSError("rate state unwritable")

        budgets = BudgetLedger(default_limits=BudgetLimits(
            requests=2, cost_usd=1.0, tokens=100, tool_calls=10, wall_seconds=1000))
        auto = _autonomy(limiter=UnrecordableLimiter(), budgets=budgets)

        before = budgets.for_scope("a").usage()
        denied = auto.authorize("a", "x", cost_usd=0.25, tokens=20, tool_calls=1)
        assert denied.allowed is False and denied.gate == "record"
        after = budgets.for_scope("a").usage()
        assert after["requests"] == before["requests"]
        assert after["cost_usd"] == before["cost_usd"]
        assert after["tokens"] == before["tokens"]
        assert after["tool_calls"] == before["tool_calls"]

        # And the refunded allowance is really available again.
        auto.limiter = RateLimiter(rate=1000)
        assert auto.authorize("a", "x").allowed is True

    def test_gates_run_in_documented_order_and_stop_at_first_refusal(self):
        log = []

        class Switch:
            def is_engaged(self):
                log.append("kill_switch")
                return False

        class Governor:
            def evaluate(self):
                log.append("governor")
                return GovernorState(mode="normal", reasons=[], reading={})

            @staticmethod
            def permits(mode, work):
                return True

        class Limiter:
            allowed = True

            def check(self, scope):
                log.append("rate")
                return RateDecision(self.allowed, 0.0, 1, "ok" if self.allowed else "rate limit reached")

            def allow(self, scope, consume=True):
                log.append("rate_consume")
                return RateDecision(True, 0.0, 0, "ok")

        class Guard:
            def record(self, action, signature, progress):
                log.append("runaway")
                return None

        class BudgetSpy:
            def check(self, **kw):
                log.append("budget_check")
                return BudgetCheck(True, "ok", [], {"requests": 0})

            def consume(self, **kw):
                log.append("budget_consume")

            def remaining(self):
                return {"requests": 0}

        class Ledger:
            def for_scope(self, scope):
                log.append("budget")
                return BudgetSpy()

        def build(limiter):
            auto = BoundedAutonomy(budgets=Ledger(), limiter=limiter, governor=Governor(),
                                   kill_switch=Switch())
            auto._guards["a"] = Guard()
            return auto

        assert build(Limiter()).authorize("a", "x").allowed is True
        assert log == ["kill_switch", "governor", "rate", "runaway", "budget",
                       "budget_check", "budget_consume", "rate_consume"]

        # A refusal short-circuits: no later gate is consulted or consumed.
        log.clear()
        denying = Limiter()
        denying.allowed = False
        assert build(denying).authorize("a", "x").allowed is False
        assert log == ["kill_switch", "governor", "rate"]

    def test_each_gate_short_circuits_and_refusal_consumes_nothing(self):
        # The documented order is kill switch -> governor -> rate -> runaway ->
        # budget. Every gate must be able to refuse on its own, a refusal at one
        # gate must stop every later gate from being consulted, and a refusal
        # must consume nothing (refused-is-free). This pins the ordering at every
        # position, not just at the rate gate.
        class Finding:
            kind = "repetition"
            reason = "repeated"

            def to_dict(self):
                return {"kind": self.kind}

        class Switch:
            def __init__(self, log, engage=False):
                self.log, self.engage = log, engage

            def is_engaged(self):
                self.log.append("kill_switch")
                return self.engage

        class Governor:
            def __init__(self, log, block=False):
                self.log, self.block = log, block

            def evaluate(self):
                self.log.append("governor")
                return GovernorState(mode="normal", reasons=[], reading={})

            def permits(self, mode, work):
                self.log.append("governor_permits")
                return not self.block

        class Limiter:
            def __init__(self, log, deny=False):
                self.log, self.deny = log, deny

            def check(self, scope):
                self.log.append("rate")
                return RateDecision(not self.deny, 0.0, 0,
                                    "rate limit reached" if self.deny else "ok")

            def allow(self, scope, consume=True):
                self.log.append("rate_consume")
                return RateDecision(True, 0.0, 0, "ok")

        class Guard:
            def __init__(self, log, flag=False):
                self.log, self.flag = log, flag

            def record(self, action, signature, progress):
                self.log.append("runaway")
                return Finding() if self.flag else None

        class BudgetSpy:
            def __init__(self, log, deny=False):
                self.log, self.deny = log, deny

            def check(self, **kw):
                self.log.append("budget_check")
                return BudgetCheck(not self.deny,
                                   "budget exhausted" if self.deny else "ok",
                                   [], {"requests": 0})

            def consume(self, **kw):
                self.log.append("budget_consume")

            def remaining(self):
                return {"requests": 0}

        class Ledger:
            def __init__(self, log, deny=False):
                self.log, self.deny = log, deny

            def for_scope(self, scope):
                self.log.append("budget")
                return BudgetSpy(self.log, deny=self.deny)

        def run(engage=False, block=False, deny_rate=False, flag=False, deny_budget=False):
            log = []
            auto = BoundedAutonomy(
                budgets=Ledger(log, deny=deny_budget),
                limiter=Limiter(log, deny=deny_rate),
                governor=Governor(log, block=block),
                kill_switch=Switch(log, engage=engage),
            )
            auto._guards["a"] = Guard(log, flag=flag)
            return auto.authorize("a", "x"), log

        # Success consults every gate in order and only then consumes.
        decision, log = run()
        assert decision.allowed is True
        assert log == ["kill_switch", "governor", "governor_permits", "rate",
                       "runaway", "budget", "budget_check", "budget_consume",
                       "rate_consume"]

        # Kill switch refusal: nothing after the switch is consulted.
        decision, log = run(engage=True)
        assert decision.allowed is False and "kill switch" in decision.reason
        assert log == ["kill_switch"]

        # Governor refusal: rate, runaway, budget and all consumption skipped.
        decision, log = run(block=True)
        assert decision.allowed is False and "resource mode" in decision.reason
        assert log == ["kill_switch", "governor", "governor_permits"]

        # Rate refusal: runaway, budget and consumption skipped.
        decision, log = run(deny_rate=True)
        assert decision.allowed is False and "rate limit" in decision.reason
        assert log == ["kill_switch", "governor", "governor_permits", "rate"]

        # Runaway refusal: the budget is never consulted or charged.
        decision, log = run(flag=True)
        assert decision.allowed is False and "runaway" in decision.reason
        assert log == ["kill_switch", "governor", "governor_permits", "rate",
                       "runaway"]

        # Budget refusal: checked but not consumed, and the rate hit is not
        # recorded either (a refused action is free).
        decision, log = run(deny_budget=True)
        assert decision.allowed is False and "budget" in decision.reason
        assert log == ["kill_switch", "governor", "governor_permits", "rate",
                       "runaway", "budget", "budget_check"]

    def test_degraded_mode_blocks_optional_but_allows_essential(self):
        auto = _autonomy(governor=_governor(99, 20, 30))
        assert auto.authorize("a", "x", work="optional").allowed is False
        assert auto.authorize("a", "x", work="essential").allowed is True

    def test_scopes_are_isolated(self):
        ledger = BudgetLedger(default_limits=BudgetLimits(cost_usd=0.05, tokens=1000, requests=100,
                                                          tool_calls=100, wall_seconds=1000))
        auto = _autonomy(budgets=ledger, limiter=RateLimiter(rate=1000))
        assert auto.authorize("a", "x", cost_usd=0.05).allowed is True
        assert auto.authorize("a", "x", cost_usd=0.05).allowed is False
        assert auto.authorize("b", "x", cost_usd=0.05).allowed is True

    def test_status_shape(self):
        auto = _autonomy()
        status = auto.status()
        assert set(status) == {"kill_switch", "mode", "budgets", "rate", "failover"}

    def test_cost_recorded_in_canonical_tracker(self):
        recorded = []

        class Tracker:
            def track(self, provider, tokens, cost, model=""):
                recorded.append((provider, tokens, cost, model))

        auto = _autonomy(cost_tracker=Tracker(), limiter=RateLimiter(rate=1000))
        auto.authorize("a", "chat", cost_usd=0.02, tokens=7)
        assert recorded and recorded[0][1] == 7 and recorded[0][2] == pytest.approx(0.02)


# ---------------------------------------------------------------------------
# 7. Safety invariants
# ---------------------------------------------------------------------------

class TestSafetyInvariants:
    def test_unknown_scope_gets_bounded_default_not_unlimited(self):
        auto = _autonomy(budgets=BudgetLedger(default_limits=BudgetLimits(cost_usd=0.01)))
        assert auto.authorize("mystery", "x", cost_usd=1.0).allowed is False

    def test_gate_exposes_no_way_to_widen_limits(self):
        auto = _autonomy()
        public = [n for n in dir(auto) if not n.startswith("_")]
        assert not any("grant" in n or "escalate" in n or "unlimit" in n for n in public)

    def test_failover_never_retries_forever(self):
        fc = FailoverChain(max_attempts=2)
        for name in "abcd":
            fc.add(name, name)
        assert len(fc.plan()) == 2

    def test_zero_budget_scope_denies_all(self):
        auto = _autonomy(budgets=BudgetLedger(default_limits=BudgetLimits(
            cost_usd=0.0, tokens=0, requests=0, tool_calls=0, wall_seconds=0)))
        assert auto.authorize("a", "x").allowed is False

    def test_local_fallback_is_fail_closed_and_owner_gated(self):
        ks = LocalKillSwitch()
        assert ks.is_engaged() is False
        ks.engage("incident")
        assert ks.is_engaged() is True
        with pytest.raises(PermissionError):
            ks.disengage(owner_approved=False)  # a non-owner cannot resume autonomy
        ks.disengage(owner_approved=True, actor="owner")
        assert ks.is_engaged() is False

    def test_gate_resolves_canonical_switch_or_falls_back(self):
        # Resolution must never raise, so P8 imports without P6.
        from genesis_protocol.bounded import resolve_kill_switch

        switch = resolve_kill_switch()
        assert hasattr(switch, "is_engaged") and hasattr(switch, "status")
        # With no explicit switch, the gate picks up whatever resolved.
        assert _autonomy().kill_switch is not None


class TestGatePrecedenceIsProvenNotAssumed:
    """The documented gate order must be a property of the source, not a claim.

    The behavioural tests above drive fake gates and read the order in which they
    were consulted, which still trusts that the fakes are the only things the gate
    calls. These two tests read the gate itself: one from its source, one from a
    gate that answers with a non-boolean.
    """

    def test_source_emits_refusals_in_documented_order(self):
        # Every refusal in authorize() names a gate, and the tags appear in the
        # source in non-decreasing GATE_ORDER order. A gate moved earlier or later
        # in the code therefore fails here even if its message is unchanged.
        from genesis_protocol.bounded.autonomy import GATE_ORDER

        with open(inspect.getsourcefile(BoundedAutonomy), encoding="utf-8") as fh:
            module = ast.parse(fh.read())
        authorize = next(
            node for node in ast.walk(module)
            if isinstance(node, ast.FunctionDef) and node.name == "authorize"
        )
        tags = sorted(
            (node.value.lineno, node.value.col_offset, node.value.value)
            for node in ast.walk(authorize)
            if isinstance(node, ast.keyword)
            and node.arg == "gate"
            and isinstance(node.value, ast.Constant)
        )
        order = [tag for _, _, tag in tags]
        assert set(order) == set(GATE_ORDER), "every documented gate must be able to refuse"
        ranks = [GATE_ORDER.index(tag) for tag in order]
        assert ranks == sorted(ranks), f"gate refusals out of order: {order}"

    def test_a_non_boolean_gate_answer_refuses(self):
        # Only an explicit True is permission. A governor or limiter that answers
        # with a truthy non-boolean has not said the action is allowed, so the
        # gate must refuse it - the same rule the kill switch already follows.
        class TruthyGovernor:
            def evaluate(self):
                return GovernorState(mode="normal", reasons=[], reading={})

            @staticmethod
            def permits(mode, work):
                return 1  # truthy, but not a decision

        auto = _autonomy(governor=TruthyGovernor(), limiter=RateLimiter(rate=1000))
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and denied.gate == "governor"

        class TruthyLimiter:
            def check(self, scope):
                return RateDecision(1, 0.0, 1, "ok")

            def allow(self, scope, consume=True):
                return RateDecision(1, 0.0, 1, "ok")

        auto = _autonomy(limiter=TruthyLimiter())
        denied = auto.authorize("a", "x")
        assert denied.allowed is False and denied.gate == "rate_limit"
