from __future__ import annotations

import pathlib

import pytest

from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.research.quarantine import FindingQuarantine, FindingQuarantined

HASH_A = "a" * 64
HASH_B = "b" * 64
SECRET = "sk-" + "a" * 32


@pytest.fixture
def quarantine(tmp_path):
    return FindingQuarantine(ResearchLedger(str(tmp_path / "ledger.jsonl")))


def test_quarantine_preserves_evidence_and_blocks_reuse(quarantine):
    event = quarantine.quarantine("f-1", "contradictory evidence", HASH_A, "guardian")

    assert event["payload"]["evidence_hash"] == HASH_A
    assert event["payload"]["reuse_blocked"] is True
    assert quarantine.status("f-1") == "quarantined"
    with pytest.raises(FindingQuarantined):
        quarantine.assert_reusable("f-1")


def test_quarantine_is_idempotent_and_history_is_append_only(quarantine):
    first = quarantine.quarantine("f-1", "challenge", HASH_A, "reviewer")
    second = quarantine.quarantine("f-1", "duplicate challenge", HASH_A, "reviewer")

    assert first["hash"] == second["hash"]
    assert len(quarantine.history("f-1")) == 1
    assert quarantine.ledger.verify()["ok"] is True


def test_history_redacts_free_text_without_touching_the_chain(tmp_path):
    quarantine = FindingQuarantine(ResearchLedger(str(tmp_path / "ledger.jsonl")))
    quarantine.quarantine("f-1", f"reason with {SECRET}", HASH_A, f"actor-{SECRET}")

    served = quarantine.history("f-1")[0]
    stored = quarantine.ledger.entries()[0]

    assert SECRET not in str(served)
    assert "<redacted>" in served["payload"]["reason"]
    assert "<redacted>" in served["payload"]["actor"]
    assert SECRET in stored["payload"]["reason"]
    assert quarantine.status("f-1") == "quarantined"
    assert quarantine.ledger.verify()["ok"] is True


def test_the_quarantine_route_serves_the_redacted_history():
    app_source = (pathlib.Path(__file__).resolve().parents[1] / "web" / "app.py").read_text()
    assert "safe_history = quarantine.history(finding_id)" in app_source
    assert "safe_history = [" not in app_source


def test_release_fails_closed_without_trusted_authorizers(tmp_path):
    quarantine = FindingQuarantine(ResearchLedger(str(tmp_path / "ledger.jsonl")))
    quarantine.quarantine("f-1", "challenge", HASH_A, "guardian")

    with pytest.raises(PermissionError, match="trusted owner authorization"):
        quarantine.release(
            "f-1", new_evidence_hash=HASH_B, owner_id="owner-1",
            independent_reviewer="reviewer-1",
        )
    assert quarantine.status("f-1") == "quarantined"


def test_release_requires_both_authenticated_owner_and_verified_reviewer(tmp_path):
    owner_calls = []
    reviewer_calls = []

    def authorize_owner(owner_id, finding_id):
        owner_calls.append((owner_id, finding_id))
        return owner_id == "owner-1"

    def verify_reviewer(reviewer_id, finding_id, prior_hash, new_hash):
        reviewer_calls.append((reviewer_id, finding_id, prior_hash, new_hash))
        return reviewer_id == "reviewer-1" and prior_hash == HASH_A and new_hash == HASH_B

    quarantine = FindingQuarantine(
        ResearchLedger(str(tmp_path / "ledger.jsonl")),
        owner_authorizer=authorize_owner,
        reviewer_verifier=verify_reviewer,
    )
    quarantine.quarantine("f-1", "challenge", HASH_A, "guardian")

    with pytest.raises(PermissionError, match="owner authorization"):
        quarantine.release(
            "f-1", new_evidence_hash=HASH_B, owner_id="impostor",
            independent_reviewer="reviewer-1",
        )
    with pytest.raises(PermissionError, match="reviewer attestation"):
        quarantine.release(
            "f-1", new_evidence_hash=HASH_B, owner_id="owner-1",
            independent_reviewer="impostor",
        )

    event = quarantine.release(
        "f-1", new_evidence_hash=HASH_B, owner_id="owner-1",
        independent_reviewer="reviewer-1",
    )
    assert event["payload"]["prior_evidence_hash"] == HASH_A
    assert event["payload"]["new_evidence_hash"] == HASH_B
    assert event["payload"]["owner_id"] == "owner-1"
    assert event["payload"]["owner_authorized"] is True
    assert event["payload"]["independent_review_verified"] is True
    assert quarantine.status("f-1") == "released"
    quarantine.assert_reusable("f-1")
    assert len(quarantine.history("f-1")) == 2
    assert len(owner_calls) == 3
    assert len(reviewer_calls) == 2
    assert quarantine.ledger.verify()["ok"] is True

def test_invalid_hash_and_missing_reason_are_rejected(quarantine):
    with pytest.raises(ValueError, match="SHA-256"):
        quarantine.quarantine("f-1", "challenge", "not-a-hash", "guardian")
    with pytest.raises(ValueError, match="reason"):
        quarantine.quarantine("f-1", " ", HASH_A, "guardian")


def test_release_cannot_happen_without_active_quarantine(quarantine):
    with pytest.raises(ValueError, match="not currently quarantined"):
        quarantine.release(
            "f-1", new_evidence_hash=HASH_B, owner_id="owner-1",
            independent_reviewer="reviewer",
        )


def test_research_engine_refuses_quarantined_study_before_starting_cycle(tmp_path):
    from genesis_protocol.research.benchmarks import STUDIES
    from genesis_protocol.research.engine import ResearchEngine
    from genesis_protocol.research.sources import offline_library

    study = STUDIES["free_fall_g"]
    ledger = ResearchLedger(str(tmp_path / "engine-ledger.jsonl"))
    engine = ResearchEngine(ledger=ledger, report_dir=str(tmp_path / "reports"))
    engine.quarantine.quarantine(study.id, "contradictory evidence", HASH_A, "reviewer")

    with pytest.raises(FindingQuarantined):
        engine.run(study, offline_library())

    # No new cycle, measurement, hypothesis or report was created by the refused run.
    assert len(ledger.entries()) == 1
    assert not (tmp_path / "reports" / f"{study.id}.md").exists()


def test_two_person_release_requires_separate_evidence_bound_attestation(tmp_path):
    owner_calls = []
    reviewer_calls = []

    def authorize_owner(owner_id, finding_id):
        owner_calls.append((owner_id, finding_id))
        return owner_id == "owner-7"

    def verify_reviewer(reviewer_id, finding_id, prior_hash, new_hash):
        reviewer_calls.append((reviewer_id, finding_id, prior_hash, new_hash))
        return (reviewer_id == "reviewer-9" and finding_id == "f-2"
                and prior_hash == HASH_A and new_hash == HASH_B)

    quarantine = FindingQuarantine(
        ResearchLedger(str(tmp_path / "two-person-ledger.jsonl")),
        owner_authorizer=authorize_owner,
        reviewer_verifier=verify_reviewer,
    )
    quarantine.quarantine("f-2", "challenged", HASH_A, "guardian")

    with pytest.raises(PermissionError, match="separate independent reviewer"):
        quarantine.release_with_attestation(
            "f-2", new_evidence_hash=HASH_B, owner_id="owner-7"
        )

    attestation = quarantine.attest_release(
        "f-2", new_evidence_hash=HASH_B, independent_reviewer="reviewer-9"
    )
    assert attestation["kind"] == "finding.reverification_attested"
    assert quarantine.status("f-2") == "quarantined"

    with pytest.raises(PermissionError, match="different identities"):
        quarantine.release_with_attestation(
            "f-2", new_evidence_hash=HASH_B, owner_id="reviewer-9"
        )

    released = quarantine.release_with_attestation(
        "f-2", new_evidence_hash=HASH_B, owner_id="owner-7"
    )
    assert released["kind"] == "finding.released"
    assert released["payload"]["independent_reviewer"] == "reviewer-9"
    assert released["payload"]["owner_id"] == "owner-7"
    assert quarantine.status("f-2") == "released"
    assert quarantine.ledger.verify()["ok"] is True
    assert len(owner_calls) == 1
    assert len(reviewer_calls) == 1


def test_two_person_release_rejects_stale_or_wrong_evidence_attestation(tmp_path):
    quarantine = FindingQuarantine(
        ResearchLedger(str(tmp_path / "stale-attestation.jsonl")),
        owner_authorizer=lambda owner, finding: owner == "owner",
        reviewer_verifier=lambda reviewer, finding, prior, new: reviewer == "reviewer",
    )
    quarantine.quarantine("f-3", "challenged", HASH_A, "guardian")
    quarantine.attest_release(
        "f-3", new_evidence_hash=HASH_B, independent_reviewer="reviewer"
    )

    with pytest.raises(PermissionError, match="does not match current evidence"):
        quarantine.release_with_attestation(
            "f-3", new_evidence_hash="c" * 64, owner_id="owner"
        )
    assert quarantine.status("f-3") == "quarantined"


def test_research_engine_refuses_quarantined_hypothesis_before_cycle(tmp_path):
    from genesis_protocol.research.benchmarks import STUDIES
    from genesis_protocol.research.engine import ResearchEngine
    from genesis_protocol.research.sources import offline_library

    study = STUDIES["free_fall_g"]
    ledger = ResearchLedger(str(tmp_path / "hypothesis-ledger.jsonl"))
    engine = ResearchEngine(ledger=ledger, report_dir=str(tmp_path / "reports"))
    engine.quarantine.quarantine(f"{study.id}:h1", "hypothesis challenged", HASH_A, "reviewer")

    with pytest.raises(FindingQuarantined):
        engine.run(study, offline_library())

    assert len(ledger.entries()) == 1
    assert not (tmp_path / "reports" / f"{study.id}.md").exists()
