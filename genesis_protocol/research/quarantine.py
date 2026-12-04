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

    def __init__(
        self,
        ledger: ResearchLedger,
        *,
        owner_authorizer=None,
        reviewer_verifier=None,
    ):
        self.ledger = ledger
        # These callbacks must be wired by the trusted application boundary.
        # Missing callbacks deny release; request data cannot authorize itself.
        self._owner_authorizer = owner_authorizer
        self._reviewer_verifier = reviewer_verifier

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
        owner_id: str,
        independent_reviewer: str,
    ) -> dict[str, Any]:
        """Release only when trusted app callbacks authenticate owner and reviewer.

        No caller-supplied boolean is accepted as proof. The callbacks must be
        configured by the trusted application boundary; otherwise release is
        refused. Reviewer verification receives both evidence digests so the
        verifier can bind its attestation to this exact correction.
        """
        self._validate(finding_id, new_evidence_hash)
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("authenticated owner identity is required")
        if not isinstance(independent_reviewer, str) or not independent_reviewer.strip():
            raise ValueError("independent reviewer identity is required")
        if self.status(finding_id) != self.QUARANTINED:
            raise ValueError("finding is not currently quarantined")
        if self._owner_authorizer is None or self._reviewer_verifier is None:
            raise PermissionError(
                "release is disabled: trusted owner authorization and reviewer verification are not configured"
            )
        prior = self.history(finding_id)[-1]["payload"]
        try:
            owner_ok = self._owner_authorizer(owner_id.strip(), finding_id)
        except Exception as exc:
            raise PermissionError("owner authorization could not be verified") from exc
        if owner_ok is not True:
            raise PermissionError("authenticated owner authorization was refused")
        # Do not invoke the reviewer verifier until owner authorization passes.
        try:
            reviewer_ok = self._reviewer_verifier(
                independent_reviewer.strip(), finding_id,
                prior["evidence_hash"], new_evidence_hash,
            )
        except Exception as exc:
            raise PermissionError("independent reviewer attestation could not be verified") from exc
        if reviewer_ok is not True:
            raise PermissionError("independent reviewer attestation was refused")
        return self.ledger.append(
            cycle_id=f"finding:{finding_id}",
            kind="finding.released",
            payload={
                "finding_id": finding_id,
                "prior_evidence_hash": prior["evidence_hash"],
                "new_evidence_hash": new_evidence_hash,
                "independent_reviewer": independent_reviewer.strip(),
                "owner_id": owner_id.strip(),
                "owner_authorized": True,
                "independent_review_verified": True,
                "reuse_blocked": False,
            },
        )


__all__ = ["FindingQuarantine", "FindingQuarantined"]
