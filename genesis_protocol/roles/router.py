"""Pick the specialist role a task belongs to, deterministically.

No model is called: routing is a keyword score over the role catalog, so the
same task always picks the same role and the reason can be shown. A task that
names a privileged operation is refused before any role is considered, because
routing a deploy to a role would imply that role may perform it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from genesis_protocol.agentic.planning import privileged_operation_in
from genesis_protocol.roles.catalog import ROLES, Role

# Generic words carry half the weight of a role's own `accepts` terms, so
# "backup" beats "check" when a task says both.
GENERIC_TERMS: Dict[str, Tuple[str, ...]] = {
    "research": ("khabar", "news", "source", "latest", "headline"),
    "security": ("breach", "attack", "alert", "suspicious", "spoof"),
    "recovery": ("backup", "dr", "disaster", "drill"),
    "data": ("data", "numbers", "table", "csv", "trend"),
    "verify": ("evidence", "claim", "test", "regression", "fail"),
    "interface": ("user", "message", "reply", "explain"),
    "optimize": ("cheap", "limit", "quota", "spend", "timeout"),
}

_PRIMARY_WEIGHT = 2
_GENERIC_WEIGHT = 1


@dataclass(frozen=True)
class Routing:
    """The chosen role, or a stated reason there is none."""

    role_id: Optional[str]
    score: int
    confidence: float
    reason: str
    matched: Tuple[str, ...] = field(default_factory=tuple)
    refused: bool = False

    def to_dict(self) -> Dict[str, object]:
        return {
            "role_id": self.role_id,
            "score": self.score,
            "confidence": self.confidence,
            "reason": self.reason,
            "matched": list(self.matched),
            "refused": self.refused,
        }


def _hits(text: str, terms) -> List[str]:
    found = []
    for term in terms:
        if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text):
            found.append(term)
    return found


def _score(text: str, role: Role) -> Tuple[int, List[str]]:
    primary = set(_hits(text, role.accepts))
    # A term listed twice must not count twice: generic hits are the remainder.
    generic = set(_hits(text, GENERIC_TERMS.get(role.role_id, ()))) - primary
    score = _PRIMARY_WEIGHT * len(primary) + _GENERIC_WEIGHT * len(generic)
    return score, sorted(primary | generic)


def route(task: str) -> Routing:
    """Route one instruction to a role, or explain why it was not routed."""
    text = (task or "").strip().lower()
    if not text:
        return Routing(None, 0, 0.0, "empty task")

    operation = privileged_operation_in(text)
    if operation:
        return Routing(
            None,
            0,
            0.0,
            f"'{operation}' is a privileged operation: it needs the owner, not a role",
            (operation,),
            refused=True,
        )

    best: Optional[Tuple[int, List[str], Role]] = None
    for role in ROLES:
        score, matched = _score(text, role)
        if score and (best is None or score > best[0]):
            best = (score, matched, role)

    if best is None:
        return Routing(None, 0, 0.0, "no role matched: ask the owner rather than guess")

    score, matched, role = best
    # A diminishing ratio: more matching terms raise confidence but never reach
    # certainty, because a keyword match is not evidence of understanding.
    confidence = round(score / (score + 2), 3)
    return Routing(
        role.role_id,
        score,
        confidence,
        f"matched {', '.join(matched)}",
        tuple(matched),
    )
