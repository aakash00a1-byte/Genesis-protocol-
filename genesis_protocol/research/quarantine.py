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
        """Return immutable audit events for one finding, in ledger order.

        Free text is redacted before it leaves the ledger: ``reason`` and
        ``actor`` are caller-supplied, so a secret pasted into one must not be
        re-served by a history API. Only the served copy is redacted - the
        stored record and its hash chain are untouched.
        """
        if not finding_id or not finding_id.strip():
            raise ValueError("finding_id is required")
        return [
            entry for entry in self.ledger.export(cycle_id=f"finding:{finding_id}")
            if entry.get("kind") in {"finding.quarantined", "finding.released"}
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

    def attest_release(
        self,
        finding_id: str,
        *,
        new_evidence_hash: str,
        independent_reviewer: str,
    ) -> dict[str, Any]:
        """Record a separately authenticated review bound to the exact evidence.

        The reviewer callback must be supplied by the trusted application
        boundary and must authenticate the reviewer from its own session/token,
        not from request-body identity claims. This method does not release.
        """
        self._validate(finding_id, new_evidence_hash)
        if not isinstance(independent_reviewer, str) or not independent_reviewer.strip():
            raise ValueError("independent reviewer identity is required")
        if self.status(finding_id) != self.QUARANTINED:
            raise ValueError("finding is not currently quarantined")
        if self._reviewer_verifier is None:
            raise PermissionError("independent reviewer authentication is not configured")
        prior = self.history(finding_id)[-1]["payload"]
        try:
            reviewer_ok = self._reviewer_verifier(
                independent_reviewer.strip(), finding_id,
                prior["evidence_hash"], new_evidence_hash,
            )
        except Exception as exc:
            raise PermissionError("independent reviewer authentication failed") from exc
        if reviewer_ok is not True:
            raise PermissionError("independent reviewer authentication was refused")
        return self.ledger.append(
            cycle_id=f"finding:{finding_id}",
            kind="finding.reverification_attested",
            payload={
                "finding_id": finding_id,
                "prior_evidence_hash": prior["evidence_hash"],
                "new_evidence_hash": new_evidence_hash,
                "independent_reviewer": independent_reviewer.strip(),
                "reviewer_authenticated": True,
                "reuse_blocked": True,
            },
        )

    def release_with_attestation(
        self,
        finding_id: str,
        *,
        new_evidence_hash: str,
        owner_id: str,
    ) -> dict[str, Any]:
        """Owner completes release only after a separate reviewer attested.

        The attestation must be the latest relevant event after quarantine and
        must match both evidence hashes. The owner and reviewer identities must
        differ. The caller cannot nominate a reviewer at release time.
        """
        self._validate(finding_id, new_evidence_hash)
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("authenticated owner identity is required")
        if self.status(finding_id) != self.QUARANTINED:
            raise ValueError("finding is not currently quarantined")
        if self._owner_authorizer is None:
            raise PermissionError("trusted owner authorization is not configured")
        events = self.history(finding_id)
        quarantine_event = events[-1]
        prior_hash = quarantine_event["payload"]["evidence_hash"]
        attestations = [
            entry for entry in self.ledger.entries(cycle_id=f"finding:{finding_id}")
            if entry.get("kind") == "finding.reverification_attested"
            and entry.get("seq", -1) > quarantine_event.get("seq", -1)
        ]
        if not attestations:
            raise PermissionError("separate independent reviewer attestation is required")
        attestation = attestations[-1]["payload"]
        if (attestation.get("prior_evidence_hash") != prior_hash
                or attestation.get("new_evidence_hash") != new_evidence_hash
                or attestation.get("reviewer_authenticated") is not True):
            raise PermissionError("reviewer attestation does not match current evidence")
        reviewer_id = attestation.get("independent_reviewer")
        if not isinstance(reviewer_id, str) or reviewer_id.strip() == owner_id.strip():
            raise PermissionError("owner and independent reviewer must be different identities")
        try:
            owner_ok = self._owner_authorizer(owner_id.strip(), finding_id)
        except Exception as exc:
            raise PermissionError("owner authorization could not be verified") from exc
        if owner_ok is not True:
            raise PermissionError("authenticated owner authorization was refused")
        return self.ledger.append(
            cycle_id=f"finding:{finding_id}",
            kind="finding.released",
            payload={
                "finding_id": finding_id,
                "prior_evidence_hash": prior_hash,
                "new_evidence_hash": new_evidence_hash,
                "independent_reviewer": reviewer_id,
                "owner_id": owner_id.strip(),
                "owner_authorized": True,
                "independent_review_verified": True,
                "reuse_blocked": False,
            },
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
