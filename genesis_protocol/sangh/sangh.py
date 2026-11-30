"""The AI Sangh: several models coordinated, with the owner still in charge.

It composes what already exists rather than rebuilding it:

* ``ai/provider_chain`` decides what is configured, and ``ai/council`` already
  knows how to ask several members and score their answers;
* ``ai/independence`` says how much an agreement is worth (it always answers
  "not evidence");
* ``research/ledger`` gives one append-only, hash-chained provenance record.

What Sangh adds is the part that was missing: **identity per member**, routing on
capability/cost/reliability, an evidence-first resolution rule, and an owner
decision that is recorded rather than assumed.

What it deliberately cannot do: merge, deploy, push, change a rule, or approve
its own work. There is no method for any of those, and
``tests/test_sangh.py`` asserts their absence.
"""

from __future__ import annotations

from .authority import APPROVED, REJECTED, AuthorityError, OwnerAuthority, OwnerDecision
from .deliberation import (
    CONSENSUS_UNVERIFIED,
    RESOLVED_BY_EVIDENCE,
    UNRESOLVED,
    Analysis,
    Deliberation,
    Resolution,
)
from .history import SanghHistory
from .members import MemberError, MemberRegistry, SanghMember
from .router import RoutingDecision, RoutingError, route


class Sangh:
    """The roster, the router, the deliberations and the record."""

    def __init__(self, registry: MemberRegistry | None = None,
                 history: SanghHistory | None = None,
                 authority: OwnerAuthority | None = None) -> None:
        self.registry = registry or MemberRegistry()
        self.history = history or SanghHistory()
        self.authority = authority or OwnerAuthority([])

    # -- roster ------------------------------------------------------------
    def sync_roster(self, members: list[SanghMember] | None = None) -> list[SanghMember]:
        """Register whatever is configured now, without duplicating or inventing.

        Members already on the roster keep their track record. A provider that
        has gone away keeps its entry too: its history happened, and deleting it
        would make the record disagree with the ledger.
        """
        if members is None:
            from .roster import roster_from_runtime

            members = roster_from_runtime()
        added: list[SanghMember] = []
        for member in members:
            if self.registry.has(member.id):
                continue
            added.append(self.register(member))
        return added

    def roster(self) -> dict:
        return self.registry.to_dict()

    def register(self, member: SanghMember) -> SanghMember:
        registered = self.registry.add(member)
        self.history.record(f"member:{member.id}", "member_registered", member.to_dict())
        return registered

    def record_outcome(self, member_id: str, ok: bool) -> None:
        member = self.registry.get(member_id)
        member.record_outcome(ok)
        self.history.record(f"member:{member_id}", "member_outcome",
                            {"ok": ok, "reliability": round(member.reliability, 3)})

    # -- routing -----------------------------------------------------------
    def route(self, task_id: str, capability: str, **kwargs) -> RoutingDecision:
        decision = route(task_id, capability, self.registry, **kwargs)
        self.history.record(task_id, "routed", decision.to_dict())
        return decision

    # -- deliberation ------------------------------------------------------
    def deliberate(self, task_id: str, analyses: list[Analysis]) -> Resolution:
        deliberation = Deliberation(task_id)
        for analysis in analyses:
            deliberation.add(analysis)
            payload = analysis.to_dict()
            payload["registered_member"] = self.registry.has(analysis.member_id)
            self.history.record(task_id, "analysis", payload)
        resolution = deliberation.resolve()
        self.history.record(task_id, "resolution", resolution.to_dict())
        return resolution

    # -- authority ---------------------------------------------------------
    def _already_decided(self, task_id: str) -> dict | None:
        """The decision already recorded for this task, if there is one."""
        for entry in self.history.task(task_id):
            if entry.get("kind") in ("accepted_by_evidence", "owner_decision"):
                return entry
        return None

    def accept(self, resolution: Resolution, *, owner_id: str, decision: str,
               note: str = "", deliberation=None) -> OwnerDecision:
        # A task is decided once. Replaying an acceptance - the same resolution
        # handed in again - must not produce a second approval, and must not
        # overwrite the first one's record.
        decided = self._already_decided(resolution.task_id)
        if decided is not None:
            raise AuthorityError(
                f"task '{resolution.task_id}' was already decided "
                f"({decided.get('kind')}); a decision is not replayable")
        if not self.authority.requires_owner(resolution):
            # ``owner_required`` is a field on a dataclass, so it is not proof on
            # its own: anyone can build a Resolution that claims evidence decided
            # it. The deliberation is re-resolved here and must produce exactly
            # this resolution, from analyses that carry usable verification.
            if deliberation is None:
                raise AuthorityError(
                    "an evidence decision needs the deliberation that produced it; "
                    "a status field is not proof of independent verification")
            if str(getattr(deliberation, "task_id", "")) != resolution.task_id:
                raise AuthorityError(
                    f"the deliberation is for task '{getattr(deliberation, 'task_id', '')}' "
                    f"but the resolution claims '{resolution.task_id}'")
            recomputed = deliberation.resolve()
            if recomputed.to_dict() != resolution.to_dict():
                raise AuthorityError(
                    "the resolution does not match what the deliberation produces")
            if recomputed.status != RESOLVED_BY_EVIDENCE:
                raise AuthorityError(
                    f"the deliberation resolved '{recomputed.status}', not by evidence")
            accepted = OwnerDecision(
                resolution.task_id, owner_id="", decision=APPROVED,
                note="decided by independent evidence; no owner action required",
                decided_by="evidence")
            self.history.record(resolution.task_id, "accepted_by_evidence",
                                {**resolution.to_dict(), **accepted.to_dict()})
            return accepted
        owner_decision = self.authority.decide(
            resolution, owner_id=owner_id, decision=decision, note=note)
        self.history.record(resolution.task_id, "owner_decision",
                            owner_decision.to_dict())
        return owner_decision

    def accept_deliberation(self, deliberation, *, owner_id: str = "",
                            decision: str = APPROVED, note: str = "") -> OwnerDecision:
        """Accept a deliberation's own resolution, which is the only honest source."""
        return self.accept(deliberation.resolve(), owner_id=owner_id,
                           decision=decision, note=note, deliberation=deliberation)

    # -- reporting ---------------------------------------------------------
    def status(self) -> dict:
        return {
            "members": len(self.registry),
            "families": sorted(self.registry.families()),
            "owner_configured": self.authority.configured,
            "history": self.history.verify(),
            "tasks": self.history.tasks(),
            "capabilities": sorted({c for m in self.registry.all() for c in m.capabilities}),
            "can_merge": False,
            "can_deploy": False,
            "can_approve_own_work": False,
        }


_SANGH: Sangh | None = None


def get_sangh() -> Sangh:
    """Process-wide instance, wired to the environment's owner ids.

    One instance per process on purpose: the roster's track record and the
    in-flight task ids only mean something if every request sees the same Sangh.
    """
    global _SANGH
    if _SANGH is None:
        import os

        owners = [o for o in os.environ.get("GLUTEN_OWNER_IDS", "").split(",") if o.strip()]
        _SANGH = Sangh(authority=OwnerAuthority(owners))
    _SANGH.sync_roster()
    return _SANGH


def reset_sangh() -> None:
    """Drop the process-wide instance (tests and configuration reloads)."""
    global _SANGH
    _SANGH = None


__all__ = [
    "APPROVED", "REJECTED", "CONSENSUS_UNVERIFIED", "RESOLVED_BY_EVIDENCE", "UNRESOLVED",
    "Analysis", "AuthorityError", "Deliberation", "MemberError", "MemberRegistry",
    "OwnerAuthority", "OwnerDecision", "Resolution", "RoutingDecision", "RoutingError",
    "Sangh", "SanghHistory", "SanghMember", "get_sangh", "reset_sangh", "route",
]
