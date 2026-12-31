"""Bounded autonomous work (V7 P8).

Ties the P8 primitives into one gate that every autonomous action passes through.
An action is allowed only if **all** of these hold, checked in order, each able to
refuse on its own:

1. the emergency kill switch (shared with P6) is not engaged;
2. the resource governor's mode permits the kind of work;
3. the scope's rate limit has room;
4. the runaway guard has not flagged the current step stream;
5. the scope's budget has room.

On success the action's cost/tokens are consumed and the step is recorded. On any
refusal the reason is returned and nothing is consumed - a refused action is free.

The controller performs no work itself; it only decides. This keeps autonomy
bounded and auditable, and lets the same gate wrap chat, tool calls, background
tasks and provider calls. Provider failure recovery is delegated to
:class:`FailoverChain`; degradation to :class:`ResourceGovernor`.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from genesis_protocol.bounded.budget import BudgetExceeded, BudgetLedger
from genesis_protocol.bounded.failover import FailoverChain
from genesis_protocol.bounded.governor import ResourceGovernor
from genesis_protocol.bounded.ratelimit import RateLimiter
from genesis_protocol.bounded.runaway import RunawayGuard


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


# The gate order is data, not prose, so a test can assert that a refusal names
# the earliest failing gate. Each entry can refuse on its own and can only do so
# after every earlier gate has allowed the action.
GATE_ORDER = ("kill_switch", "governor", "rate_limit", "runaway", "budget", "record")


@dataclass
class AutonomyDecision:
    allowed: bool
    reason: str
    scope: str
    action: str
    mode: str = "normal"
    gate: str = ""
    runaway: Optional[Dict[str, Any]] = None
    remaining: Dict[str, Any] = field(default_factory=dict)
    at: str = field(default_factory=_utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BoundedAutonomy:
    """The single gate for bounded autonomous work."""

    def __init__(
        self,
        budgets: Optional[BudgetLedger] = None,
        limiter: Optional[RateLimiter] = None,
        governor: Optional[ResourceGovernor] = None,
        failover: Optional[FailoverChain] = None,
        kill_switch: Optional[Any] = None,
        cost_tracker: Optional[Any] = None,
    ):
        self.budgets = budgets or BudgetLedger()
        self.limiter = limiter or RateLimiter()
        self.governor = governor or ResourceGovernor()
        self.failover = failover or FailoverChain()
        self._kill_switch = kill_switch
        self._cost_tracker = cost_tracker
        self._guards: Dict[str, RunawayGuard] = {}

    @property
    def kill_switch(self) -> Any:
        if self._kill_switch is None:
            from genesis_protocol.bounded.emergency import resolve_kill_switch

            self._kill_switch = resolve_kill_switch()
        return self._kill_switch

    @property
    def cost_tracker(self) -> Any:
        if self._cost_tracker is None:
            from genesis_protocol.survival.cost_tracker import get_cost_tracker

            self._cost_tracker = get_cost_tracker()
        return self._cost_tracker

    def guard_for(self, scope: str) -> RunawayGuard:
        guard = self._guards.get(scope)
        if guard is None:
            guard = RunawayGuard()
            self._guards[scope] = guard
        return guard

    # -- the gate -------------------------------------------------------------

    def authorize(
        self,
        scope: str,
        action: str,
        work: str = "standard",
        signature: str = "",
        progress: str = "",
        cost_usd: float = 0.0,
        tokens: int = 0,
        tool_calls: int = 0,
    ) -> AutonomyDecision:
        """Decide whether one autonomous action may proceed (and consume if so)."""
        # 1. kill switch - an unreadable emergency stop is treated as engaged,
        #    never as permission to proceed.
        try:
            engaged = self.kill_switch.is_engaged()
        except Exception:
            engaged = True
        # Only an explicit False means the emergency stop is clear. None,
        # malformed values, and truthy values all deny work.
        if engaged is not False:
            return AutonomyDecision(False, "kill switch engaged", scope, action, gate="kill_switch")

        # 2. resource governor - like the kill switch, an unreadable state must
        #    deny work rather than crash the gate or let it through.
        try:
            state = self.governor.evaluate()
            permitted = self.governor.permits(state.mode, work)
        except Exception:
            return AutonomyDecision(False, "resource mode unavailable", scope, action,
                                    gate="governor")
        # Like the emergency stop, only an explicit True permits work: a
        # non-boolean answer is not evidence of a healthy mode.
        if permitted is not True:
            return AutonomyDecision(False, f"resource mode '{state.mode}' blocks '{work}' work",
                                    scope, action, mode=state.mode, gate="governor")

        # 3. rate limit (checked, not consumed - a refused action costs nothing).
        #    Like the gates above, an unreadable limiter denies work.
        try:
            rate = self.limiter.check(scope)
            rate_allowed, rate_reason = rate.allowed is True, rate.reason
        except Exception:
            return AutonomyDecision(False, "rate limiter unavailable", scope, action,
                                    mode=state.mode, gate="rate_limit")
        if not rate_allowed:
            return AutonomyDecision(False, rate_reason, scope, action, mode=state.mode,
                                    gate="rate_limit")

        # 4. runaway guard (records the attempt stream, so a loop of denied
        #    attempts is still detected)
        try:
            finding = self.guard_for(scope).record(action, signature, progress)
        except Exception:
            return AutonomyDecision(False, "runaway guard unavailable", scope, action,
                                    mode=state.mode, gate="runaway")
        if finding is not None:
            # A guard that returns something that cannot be read is as unusable
            # as one that raises: refuse, do not let the formatting raise past
            # the gate.
            try:
                reason = f"runaway {finding.kind}: {finding.reason}"
                detail = finding.to_dict()
            except Exception:
                return AutonomyDecision(False, "runaway guard unavailable", scope, action,
                                        mode=state.mode, gate="runaway")
            return AutonomyDecision(False, reason, scope, action, mode=state.mode,
                                    gate="runaway", runaway=detail)

        # 5. budget - an unreadable ledger denies work rather than raising past
        #    the gate, and nothing is consumed on a refusal.
        try:
            budget = self.budgets.for_scope(scope)
            check = budget.check(cost_usd=cost_usd, tokens=tokens, tool_calls=tool_calls)
            check_allowed, check_reason, check_remaining = (
                check.allowed, check.reason, check.remaining)
        except Exception:
            return AutonomyDecision(False, "budget unavailable", scope, action, mode=state.mode,
                                    gate="budget")
        if not check_allowed:
            return AutonomyDecision(False, check_reason, scope, action, mode=state.mode,
                                    gate="budget", remaining=check_remaining)
        try:
            budget.consume(cost_usd=cost_usd, tokens=tokens, tool_calls=tool_calls)
        except BudgetExceeded as exc:  # race between check and consume
            return AutonomyDecision(False, str(exc), scope, action, mode=state.mode,
                                    gate="budget")
        except Exception:
            # The ledger could be checked but not written (e.g. a disk error).
            # Refuse rather than raise past the gate; the cost stays charged.
            return AutonomyDecision(False, "budget unavailable", scope, action, mode=state.mode,
                                    gate="budget")

        # All gates passed: record the rate hit and the cost. If the hit cannot
        # be recorded the action is uncounted, so refuse it - and give back the
        # budget it was charged, because a refused action is free.
        def _refund() -> None:
            try:
                budget.release(cost_usd=cost_usd, tokens=tokens, requests=1,
                               tool_calls=tool_calls)
            except Exception:
                pass

        try:
            hit = self.limiter.allow(scope, consume=True)
        except Exception:
            _refund()
            return AutonomyDecision(False, "rate limiter unavailable", scope, action,
                                    mode=state.mode, gate="record")
        # The limiter re-checks before it records, so another caller may have
        # taken the last slot since step 3. An unrecorded hit means uncounted
        # work, so a limiter that answers not-allowed (or nothing readable)
        # must refuse rather than let the action through.
        if getattr(hit, "allowed", False) is not True:
            _refund()
            reason = getattr(hit, "reason", "") or "rate limit reached"
            return AutonomyDecision(False, reason, scope, action, mode=state.mode,
                                    gate="record")
        if cost_usd > 0:
            try:
                self.cost_tracker.track("bounded", tokens, cost_usd, model=action)
            except Exception:
                pass
        # The decision is already "allowed" and the budget already charged, so
        # an unreadable remaining() must not raise past the gate; report empty.
        try:
            remaining = budget.remaining()
        except Exception:
            remaining = {}
        return AutonomyDecision(True, "within all bounds", scope, action, mode=state.mode,
                                remaining=remaining)

    # -- provider recovery ----------------------------------------------------

    def next_provider(self) -> Optional[Dict[str, Any]]:
        candidate = self.failover.next_candidate()
        return candidate.to_dict() if candidate else None

    def report_provider(self, name: str, ok: bool, error: str = "") -> Dict[str, Any]:
        return self.failover.report(name, ok, error).to_dict()

    # -- read side ------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        return {
            "kill_switch": self.kill_switch.status(),
            "mode": self.governor.mode(),
            "budgets": self.budgets.status(),
            "rate": self.limiter.status(),
            "failover": self.failover.status(),
        }


_default: Optional[BoundedAutonomy] = None


def get_bounded_autonomy() -> BoundedAutonomy:
    global _default
    if _default is None:
        _default = BoundedAutonomy()
    return _default
