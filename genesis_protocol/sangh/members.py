"""Sangh members: one entry per model, with its real identity and its record.

A member is not "an AI" - it is a specific provider/model pair with a declared
capability set, a cost tier and a track record. Keeping them separate is what
lets the router choose on evidence (capability, cost, reliability) instead of on
whichever provider happens to be first in a dict.

The family comes from ``ai/independence.py``, so two models behind the same
upstream count as one witness, not two.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from genesis_protocol.ai.independence import provider_family


class MemberError(ValueError):
    """A member was registered in a way that would misrepresent it."""


@dataclass
class SanghMember:
    id: str
    provider: str
    model: str
    capabilities: list[str] = field(default_factory=list)
    cost_tier: int = 1                 # 1 = free/local, higher = more expensive
    successes: int = 0
    failures: int = 0

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise MemberError("a member needs an id")
        if not self.provider.strip() or not self.model.strip():
            raise MemberError("a member needs a provider and a model; 'an AI' is not an identity")
        if self.cost_tier < 0:
            raise MemberError("cost tier cannot be negative")
        if not self.capabilities:
            raise MemberError("a member must declare at least one capability")

    @property
    def family(self) -> str:
        return provider_family(self.provider, self.model)

    @property
    def reliability(self) -> float:
        """Laplace-smoothed success rate: an untried member starts at 0.5."""
        return (self.successes + 1) / (self.successes + self.failures + 2)

    def can(self, capability: str) -> bool:
        return capability in self.capabilities

    def record_outcome(self, ok: bool) -> None:
        if ok:
            self.successes += 1
        else:
            self.failures += 1

    def to_dict(self) -> dict:
        return {
            "id": self.id, "provider": self.provider, "model": self.model,
            "family": self.family, "capabilities": list(self.capabilities),
            "cost_tier": self.cost_tier, "reliability": round(self.reliability, 3),
            "successes": self.successes, "failures": self.failures,
        }


class MemberRegistry:
    """The roster. Unique ids, no silent replacement."""

    def __init__(self) -> None:
        self._members: dict[str, SanghMember] = {}

    def add(self, member: SanghMember) -> SanghMember:
        if member.id in self._members:
            raise MemberError(f"member '{member.id}' already registered")
        self._members[member.id] = member
        return member

    def get(self, member_id: str) -> SanghMember:
        try:
            return self._members[member_id]
        except KeyError:
            raise MemberError(f"unknown member '{member_id}'") from None

    def has(self, member_id: str) -> bool:
        return member_id in self._members

    def remove(self, member_id: str) -> None:
        if member_id not in self._members:
            raise MemberError(f"unknown member '{member_id}'")
        del self._members[member_id]

    def all(self) -> list[SanghMember]:
        return list(self._members.values())

    def with_capability(self, capability: str) -> list[SanghMember]:
        return [m for m in self._members.values() if m.can(capability)]

    def families(self) -> set[str]:
        return {m.family for m in self._members.values()}

    def __len__(self) -> int:
        return len(self._members)

    def to_dict(self) -> dict:
        return {"members": [m.to_dict() for m in self._members.values()],
                "families": sorted(self.families())}
