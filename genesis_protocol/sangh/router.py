"""Routing: pick the member that should answer, and say why.

Three inputs, in this order:

1. **capability** - a member that cannot do the task is not a candidate;
2. **reliability** - its record on past tasks (Laplace-smoothed, so a new member
   is not punished for being new);
3. **cost** - the lower tier wins when reliability ties.

``prefer_family_not_in`` is the independence lever: once one family has answered,
the next opinion is drawn from a *different* family when one is available, so a
deliberation is not three rephrasings of one upstream.

Routing never invents a member. With no capable member it raises.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .members import MemberRegistry, SanghMember


class RoutingError(ValueError):
    """No member can take the task; the caller must not proceed without one."""


@dataclass
class RoutingDecision:
    task_id: str
    capability: str
    member: SanghMember
    reasons: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"task_id": self.task_id, "capability": self.capability,
                "member": self.member.to_dict(), "reasons": list(self.reasons),
                "alternatives": list(self.alternatives)}


def _score(member: SanghMember) -> tuple:
    # higher reliability first, then cheaper, then a stable id tiebreak
    return (-member.reliability, member.cost_tier, member.id)


def route(task_id: str, capability: str, registry: MemberRegistry, *,
          exclude: set[str] | None = None,
          prefer_family_not_in: set[str] | None = None) -> RoutingDecision:
    exclude = exclude or set()
    prefer = prefer_family_not_in or set()
    candidates = [m for m in registry.with_capability(capability) if m.id not in exclude]
    if not candidates:
        known = sorted({c for m in registry.all() for c in m.capabilities})
        raise RoutingError(
            f"no member can do '{capability}'"
            + (f" (known capabilities: {', '.join(known)})" if known else " (the roster is empty)"))

    # independence is a filter, not a tiebreak: if a family outside the set can
    # do the task, the second opinion comes from it even at lower reliability
    fresh = [m for m in candidates if m.family not in prefer] if prefer else []
    ranked = sorted(fresh or candidates, key=_score)
    chosen = ranked[0]
    reasons = [
        f"capability '{capability}' is declared",
        f"reliability {chosen.reliability:.2f} "
        f"({chosen.successes} ok / {chosen.failures} failed)",
        f"cost tier {chosen.cost_tier}",
    ]
    if prefer and fresh:
        reasons.append(f"family '{chosen.family}' adds a witness not already in the set")
    elif prefer:
        reasons.append(f"only family '{chosen.family}' could take it; independence is limited")
    return RoutingDecision(task_id, capability, chosen, reasons,
                           [m.id for m in ranked[1:]])
