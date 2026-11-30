"""The AI Sangh: multiple models coordinated, with the owner as final authority.

Routing picks on capability, cost and reliability; deliberation resolves on
evidence and never on majority; every task, analysis and decision lands in one
append-only, hash-chained history. See ``sangh.py`` for the boundaries.

Stdlib only, and it imports nothing that pulls in a network client.
"""
from .authority import APPROVED, REJECTED, AuthorityError, OwnerAuthority, OwnerDecision
from .council_adapter import analyses_from_council, deliberation_from_council, resolve_council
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
from .roster import missing_providers, roster_from_runtime
from .router import RoutingDecision, RoutingError, route
from .sangh import Sangh, get_sangh, reset_sangh

__all__ = [
    "APPROVED", "REJECTED", "CONSENSUS_UNVERIFIED", "RESOLVED_BY_EVIDENCE", "UNRESOLVED",
    "Analysis", "AuthorityError", "Deliberation", "MemberError", "MemberRegistry",
    "OwnerAuthority", "OwnerDecision", "Resolution", "RoutingDecision", "RoutingError",
    "Sangh", "SanghHistory", "SanghMember", "get_sangh", "reset_sangh", "route",
    "missing_providers", "roster_from_runtime",
    "analyses_from_council", "deliberation_from_council", "resolve_council",
]
