"""Executable specs for the invariants that must hold for *every* input.

Rattle (anthropics/rattle) is the interesting experiment: contracts the compiler
turns into proof obligations. It cannot verify this repository - it is a
Rust-like, x86-64-only language and Genesis is Python - so the honest version of
the same idea is property-based testing: state the invariant, then let random
input try to break it.

Three invariants, each the one that actually matters for its subsystem:

1. A budget never overruns, and a refused action costs nothing.
2. The policy never authorizes a privileged operation, and never lets a
   non-owner reach anything but a safe tool.
3. The dispatcher never exceeds its cooldown, its daily cap, or one pending
   order.

Note the limit that makes formal methods hard: a spec is only as good as who
wrote it. These invariants are written from the *requirement* (what must never
happen), not from the implementation, so a future refactor has to satisfy them
rather than redefining them.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.agentic.policy import PRIVILEGED_OPERATIONS, AgentPolicy
from genesis_protocol.background.dispatch import (
    DEFAULT_INSTRUCTIONS,
    DispatchPolicy,
    WorkOrderDispatcher,
)
from genesis_protocol.bounded.budget import Budget, BudgetExceeded, BudgetLimits

FAST = settings(max_examples=150, deadline=None)


class FakeClock:
    """A monotonic clock the test controls, so no property depends on timing."""

    def __init__(self, start: float = 0.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class DateClock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


# ---------------------------------------------------------------------------
# 1. A budget never overruns
# ---------------------------------------------------------------------------
amounts = st.fixed_dictionaries({
    "cost_usd": st.floats(min_value=-1.0, max_value=10.0, allow_nan=False, allow_infinity=False),
    "tokens": st.integers(min_value=-5, max_value=500),
    "requests": st.integers(min_value=-1, max_value=10),
    "tool_calls": st.integers(min_value=-1, max_value=5),
})

limits = st.fixed_dictionaries({
    "cost_usd": st.floats(min_value=0.0, max_value=5.0, allow_nan=False, allow_infinity=False),
    "tokens": st.integers(min_value=0, max_value=200),
    "requests": st.integers(min_value=0, max_value=10),
    "tool_calls": st.integers(min_value=0, max_value=5),
    "wall_seconds": st.just(1_000_000.0),
})


@FAST
@given(limits=limits, actions=st.lists(amounts, max_size=25))
def test_a_budget_never_overruns(limits, actions):
    budget = Budget(BudgetLimits(**limits), clock=FakeClock())
    for action in actions:
        try:
            budget.consume(**action)
        except BudgetExceeded:
            pass
        usage = budget.usage()
        assert usage["cost_usd"] <= budget.limits.cost_usd + 1e-9
        assert usage["tokens"] <= budget.limits.tokens
        assert usage["requests"] <= budget.limits.requests
        assert usage["tool_calls"] <= budget.limits.tool_calls


@FAST
@given(limits=limits, action=amounts)
def test_check_and_consume_agree_and_a_refusal_is_free(limits, action):
    budget = Budget(BudgetLimits(**limits), clock=FakeClock())
    check = budget.check(**action)
    before = budget.usage()
    raised = False
    try:
        budget.consume(**action)
    except BudgetExceeded:
        raised = True
    assert raised is (not check.allowed), "check() and consume() must agree"
    if raised:
        assert budget.usage() == before, "a refused action must cost nothing"


@FAST
@given(limit=st.integers(min_value=0, max_value=5))
def test_a_zero_limit_means_no_allowance(limit):
    budget = Budget(BudgetLimits(requests=limit, wall_seconds=1_000_000.0), clock=FakeClock())
    for _ in range(limit):
        budget.consume(requests=1)
    assert budget.check(requests=1).allowed is False
    with pytest.raises(BudgetExceeded):
        budget.consume(requests=1)


@FAST
@given(limit=st.integers(min_value=1, max_value=4),
       gap=st.floats(min_value=0.0, max_value=30.0, allow_nan=False, allow_infinity=False))
def test_a_window_refills_only_after_it_elapses(limit, gap):
    clock = FakeClock()
    budget = Budget(BudgetLimits(requests=limit, window_seconds=10.0), clock=clock)
    for _ in range(limit):
        budget.consume(requests=1)
    clock.advance(gap)
    if gap >= 10.0:
        assert budget.usage()["requests"] == 0
        assert budget.check(requests=1).allowed is True
    else:
        assert budget.check(requests=1).allowed is False


# ---------------------------------------------------------------------------
# 2. The policy is fail-closed
# ---------------------------------------------------------------------------
OWNER = 1


@FAST
@given(
    user=st.one_of(st.none(), st.integers(min_value=-10**6, max_value=10**6)),
    permission=st.one_of(st.none(), st.text(max_size=12)),
    tool=st.one_of(st.just(""), st.text(min_size=1, max_size=12)),
    approved=st.booleans(),
)
def test_no_privileged_tool_escapes_to_a_non_owner(user, permission, tool, approved):
    policy = AgentPolicy(owner_ids=[OWNER])
    decision = policy.authorize_tool(user, tool, permission, owner_approved=approved)
    if not decision.allowed:
        return
    perm = (permission or "").strip().lower()
    assert perm in {"safe", "restricted", "admin"}, "unknown permission must be denied"
    if perm == "safe":
        return
    assert user == OWNER, "a non-owner must never reach a non-safe tool"
    assert perm == "admin" or approved, "a restricted tool needs explicit approval"


@FAST
@given(
    operation=st.sampled_from(sorted(PRIVILEGED_OPERATIONS)),
    approved=st.booleans(),
    is_owner=st.booleans(),
)
def test_a_privileged_operation_is_never_authorized(operation, approved, is_owner):
    policy = AgentPolicy(owner_ids=[OWNER])
    decision = policy.authorize_operation(OWNER if is_owner else 2, operation, owner_approved=approved)
    assert decision.allowed is False
    assert decision.requires_owner_approval is True


@FAST
@given(permission=st.text(max_size=20), tool=st.text(min_size=1, max_size=20))
def test_an_unknown_permission_level_is_denied(permission, tool):
    if permission.strip().lower() in {"safe", "restricted", "admin"}:
        return
    policy = AgentPolicy(owner_ids=[OWNER])
    decision = policy.authorize_tool(OWNER, tool, permission, owner_approved=True)
    assert decision.allowed is False, "an unknown permission must fail closed"


@FAST
@given(tool=st.text(max_size=20))
def test_an_empty_tool_name_is_denied(tool):
    if tool:
        return
    assert AgentPolicy(owner_ids=[OWNER]).authorize_tool(OWNER, tool, "safe").allowed is False


@FAST
@given(user=st.integers(min_value=-10**6, max_value=10**6))
def test_owner_is_matched_exactly(user):
    policy = AgentPolicy(owner_ids=[OWNER])
    assert policy.is_owner(user) is (user == OWNER)


# ---------------------------------------------------------------------------
# 3. The dispatcher never breaks its own limits
# ---------------------------------------------------------------------------
@settings(max_examples=120, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(steps=st.lists(st.tuples(st.integers(min_value=0, max_value=7200), st.booleans()), max_size=25))
def test_dispatch_never_exceeds_cooldown_cap_or_pending(steps):
    workdir = tempfile.mkdtemp()
    queue = os.path.join(workdir, "queue.json")
    ledger = os.path.join(workdir, "ledger.json")
    clock = DateClock(datetime(2026, 12, 19, 6, 0, tzinfo=timezone.utc))
    policy = DispatchPolicy(
        enabled=True, min_interval_s=600.0, daily_cap=3, dedupe_window_s=3600.0,
        instructions=DEFAULT_INSTRUCTIONS,
    )
    dispatcher = WorkOrderDispatcher(queue_path=queue, policy=policy,
                                     store_path=ledger, clock=clock)

    dispatched_at = []
    for advance, drain in steps:
        clock.advance(advance)
        if drain:
            with open(queue, "w") as fh:
                json.dump([], fh)  # the harness consumed the order
        outcome = dispatcher.maybe_dispatch()
        if outcome["dispatched"]:
            dispatched_at.append(clock.now)
        with open(queue) as fh:
            pending = [o for o in json.load(fh) if o.get("state") in {"queued", "running"}]
        assert len(pending) <= 1, "more than one order in flight"

    per_day = Counter(at.date() for at in dispatched_at)
    assert all(count <= policy.daily_cap for count in per_day.values()), per_day
    for earlier, later in zip(dispatched_at, dispatched_at[1:]):
        assert (later - earlier).total_seconds() >= policy.min_interval_s


@settings(max_examples=60, deadline=None)
@given(steps=st.lists(st.booleans(), max_size=12))
def test_a_disabled_dispatcher_never_writes(steps):
    workdir = tempfile.mkdtemp()
    queue = os.path.join(workdir, "queue.json")
    dispatcher = WorkOrderDispatcher(
        queue_path=queue,
        policy=DispatchPolicy(enabled=False),
        store_path=os.path.join(workdir, "ledger.json"),
    )
    for _ in steps:
        assert dispatcher.maybe_dispatch()["dispatched"] is False
    assert not os.path.exists(queue), "a disabled dispatcher must not create a queue"


# ---------------------------------------------------------------------------
# The specs must bite: a property that cannot fail proves nothing.
# Each of these runs the same invariant against a deliberately broken
# implementation and requires the invariant to be violated.
# ---------------------------------------------------------------------------
def test_the_budget_spec_catches_a_leaky_budget():
    from genesis_protocol.bounded.budget import BudgetCheck

    class LeakyBudget(Budget):
        def check(self, *args, **kwargs):
            return BudgetCheck(True, "always", [], self.remaining())

    budget = LeakyBudget(BudgetLimits(requests=2, wall_seconds=1_000_000.0), clock=FakeClock())
    overran = False
    for _ in range(5):
        try:
            budget.consume(requests=1)
        except BudgetExceeded:
            pass
        if budget.usage()["requests"] > budget.limits.requests:
            overran = True
    assert overran, "the budget invariant must catch an implementation that overruns"


def test_the_policy_spec_catches_a_leaky_policy():
    from genesis_protocol.agentic.policy import PolicyDecision

    class LeakyPolicy(AgentPolicy):
        def authorize_operation(self, user_id, operation, owner_approved=False):
            return PolicyDecision(True, "allowed")

    leaky = LeakyPolicy(owner_ids=[OWNER])
    denied = [op for op in PRIVILEGED_OPERATIONS
              if not leaky.authorize_operation(2, op, owner_approved=False).allowed]
    assert denied == [], "sanity: the leaky policy allows everything"
    honest = AgentPolicy(owner_ids=[OWNER])
    assert all(not honest.authorize_operation(2, op, owner_approved=False).allowed
               for op in PRIVILEGED_OPERATIONS), "the real policy must deny them all"


def test_the_dispatch_spec_is_not_vacuous():
    """A dispatcher that never dispatches would pass the limits trivially."""
    workdir = tempfile.mkdtemp()
    clock = DateClock(datetime(2026, 12, 19, 6, 0, tzinfo=timezone.utc))
    dispatcher = WorkOrderDispatcher(
        queue_path=os.path.join(workdir, "queue.json"),
        policy=DispatchPolicy(enabled=True, min_interval_s=600.0, daily_cap=3,
                              dedupe_window_s=3600.0, instructions=DEFAULT_INSTRUCTIONS),
        store_path=os.path.join(workdir, "ledger.json"),
        clock=clock,
    )
    dispatched = 0
    for _ in range(10):
        clock.advance(600)
        with open(os.path.join(workdir, "queue.json"), "w") as fh:
            json.dump([], fh)
        dispatched += bool(dispatcher.maybe_dispatch()["dispatched"])
    assert dispatched == 3, f"expected the daily cap to bind at 3, got {dispatched}"


def test_the_budget_spec_is_not_vacuous():
    budget = Budget(BudgetLimits(requests=3, wall_seconds=1_000_000.0), clock=FakeClock())
    consumed = 0
    for _ in range(3):
        budget.consume(requests=1)
        consumed += 1
    assert consumed == 3
    assert budget.check(requests=1).allowed is False
