"""The owner is the final authority, and the record must show it.

Nothing in this package can approve its own work. A resolution that was not
decided by independent evidence needs an owner decision before it is accepted,
and the acceptance is written into the same hash-chained history as the analysis
that led to it.

Fail closed: with no owner configured, *every* decision is refused. A missing
configuration must not read as "anyone may approve".
"""

from __future__ import annotations

from dataclasses import dataclass

from .deliberation import RESOLVED_BY_EVIDENCE, Resolution

APPROVED = "approved"
REJECTED = "rejected"


class AuthorityError(PermissionError):
    """An action was attempted without the authority to take it."""


@dataclass(frozen=True)
class OwnerDecision:
    task_id: str
    owner_id: str
    decision: str
    note: str = ""
    #: "owner" for a human decision, "evidence" when an independent verification
    #: decided and no owner identity was involved. Never both.
    decided_by: str = "owner"

    def to_dict(self) -> dict:
        return {"task_id": self.task_id, "owner_id": self.owner_id,
                "decision": self.decision, "note": self.note,
                "decided_by": self.decided_by}


class OwnerAuthority:
    """Only a configured owner may accept a resolution."""

    def __init__(self, owner_ids: list[str]) -> None:
        self.owner_ids = {str(o).strip() for o in owner_ids if str(o).strip()}

    @property
    def configured(self) -> bool:
        return bool(self.owner_ids)

    def requires_owner(self, resolution: Resolution) -> bool:
        """Evidence-resolved tasks do not need a decision; everything else does."""
        return resolution.status != RESOLVED_BY_EVIDENCE

    def decide(self, resolution: Resolution, *, owner_id: str, decision: str,
               note: str = "") -> OwnerDecision:
        if not self.configured:
            raise AuthorityError(
                "no owner is configured (GLUTEN_OWNER_IDS); refusing every decision")
        if str(owner_id).strip() not in self.owner_ids:
            raise AuthorityError(f"'{owner_id}' is not an owner; the decision is refused")
        if decision not in (APPROVED, REJECTED):
            raise AuthorityError(f"unknown decision '{decision}'")
        if decision == APPROVED and resolution.status == "unresolved":
            raise AuthorityError(
                "an unresolved deliberation cannot be approved as if it were answered")
        if decision == APPROVED and resolution.status != RESOLVED_BY_EVIDENCE \
                and not note.strip():
            raise AuthorityError(
                "approving a result that evidence did not decide needs a written "
                "reason in 'note'")
        return OwnerDecision(resolution.task_id, str(owner_id).strip(), decision, note)

    def self_approve(self, *args, **kwargs):
        raise AuthorityError(
            "the agent cannot approve its own work; an owner decision is required")
