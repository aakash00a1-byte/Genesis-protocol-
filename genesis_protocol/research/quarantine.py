"""Fail-closed quarantine state for research findings.

This is a bounded primitive: callers must invoke quarantine when a finding is
challenged or flagged, and must call assert_reusable before exposing a finding
to downstream work. It preserves the original evidence digest in an append-only
ResearchLedger; it never edits or deletes the original finding.
"""
from __future__ import annotations

import re
from typing import Any

from genesis_protocol.research.ledger import ResearchLedger

_HASH = re.compile(r"^[0-9a-f]{64}$")


class FindingQuarantined(PermissionError):
    """Raised when a quarantined finding is requested for reuse."""


class FindingQuarantine:
    """Append-only quarantine workflow backed by the research hash-chain ledger."""

    QUARANTINED = "quarantined"
    RELEASED = "released"
    ACTIVE = "active"

    def __init__(self, ledger: ResearchLedger):
        self.ledger = ledger

    @staticmethod
    def _validate(finding_id: str, evidence_hash: str) -> None:
        if not isinstance(finding_id, str) or not finding_id.strip():
            raise ValueError("finding_id is required")
        if not isinstance(evidence_hash, str) or not _HASH.fullmatch(evidence_hash):
            raise ValueError("evidence_hash must be a lowercase SHA-256 hex digest")

    def history(self, finding_id: str) -> list[dict[str, Any]]:
        """Return immutable audit events for one finding, in ledger order."""
        if not finding_id or not finding_id.strip():
            raise ValueError("finding_id is required")
        return [
            entry for entry in self.ledger.entries()
            if entry.get("payload", {}).get("finding_id") == finding_id
            and entry.get("kind") in {"finding.quarantined", "finding.released"}
        ]

    def status(self, finding_id: str) -> str:
        """Project the latest recorded state; an absent record is active."""
        events = self.history(finding_id)
        return events[-1]["kind"].removeprefix("finding.") if events else self.ACTIVE

    def quarantine(
        self, finding_id: str, reason: str, evidence_hash: str, actor: str
    ) -> dict[str, Any]:
        """Quarantine a finding without modifying its source evidence."""
        self._validate(finding_id, evidence_hash)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason is required")
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("actor is required")
        if self.status(finding_id) == self.QUARANTINED:
            return self.history(finding_id)[-1]
        return self.ledger.append(
            cycle_id=f"finding:{finding_id}",
            kind="finding.quarantined",
            payload={
                "finding_id": finding_id,
                "reason": reason.strip(),
                "evidence_hash": evidence_hash,
                "actor": actor.strip(),
                "reuse_blocked": True,
            },
        )

    def assert_reusable(self, finding_id: str) -> None:
        """Fail closed: downstream callers must not reuse a quarantined finding."""
        if self.status(finding_id) == self.QUARANTINED:
            raise FindingQuarantined(
                f"finding {finding_id!r} is quarantined pending independent re-verification"
            )

    def release(
        self,
        finding_id: str,
        *,
        new_evidence_hash: str,
        independent_reviewer: str,
        owner_approved: bool = False,
        reverified: bool = False,
    ) -> dict[str, Any]:
        """Release only after independent re-verification and explicit owner approval."""
        self._validate(finding_id, new_evidence_hash)
        if not owner_approved:
            raise PermissionError("owner approval is required to release a finding")
        if not reverified:
            raise PermissionError("independent re-verification is required to release a finding")
        if not isinstance(independent_reviewer, str) or not independent_reviewer.strip():
            raise ValueError("independent_reviewer is required")
        if self.status(finding_id) != self.QUARANTINED:
            raise ValueError("finding is not currently quarantined")
        prior = self.history(finding_id)[-1]["payload"]
        return self.ledger.append(
            cycle_id=f"finding:{finding_id}",
            kind="finding.released",
            payload={
                "finding_id": finding_id,
                "prior_evidence_hash": prior["evidence_hash"],
                "new_evidence_hash": new_evidence_hash,
                "independent_reviewer": independent_reviewer.strip(),
                "owner_approved": True,
                "reverified": True,
                "reuse_blocked": False,
            },
        )


__all__ = ["FindingQuarantine", "FindingQuarantined"]
