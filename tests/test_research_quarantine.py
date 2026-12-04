from __future__ import annotations

import pytest

from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.research.quarantine import FindingQuarantine, FindingQuarantined

HASH_A = "a" * 64
HASH_B = "b" * 64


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


def test_release_requires_owner_and_independent_reverification(quarantine):
    quarantine.quarantine("f-1", "challenge", HASH_A, "guardian")

    with pytest.raises(PermissionError, match="owner approval"):
        quarantine.release(
            "f-1", new_evidence_hash=HASH_B, independent_reviewer="reviewer",
            reverified=True,
        )
    with pytest.raises(PermissionError, match="re-verification"):
        quarantine.release(
            "f-1", new_evidence_hash=HASH_B, independent_reviewer="reviewer",
            owner_approved=True,
        )

    event = quarantine.release(
        "f-1", new_evidence_hash=HASH_B, independent_reviewer="independent-reviewer",
        owner_approved=True, reverified=True,
    )
    assert event["payload"]["prior_evidence_hash"] == HASH_A
    assert event["payload"]["new_evidence_hash"] == HASH_B
    assert quarantine.status("f-1") == "released"
    quarantine.assert_reusable("f-1")
    assert len(quarantine.history("f-1")) == 2
    assert quarantine.ledger.verify()["ok"] is True


def test_invalid_hash_and_missing_reason_are_rejected(quarantine):
    with pytest.raises(ValueError, match="SHA-256"):
        quarantine.quarantine("f-1", "challenge", "not-a-hash", "guardian")
    with pytest.raises(ValueError, match="reason"):
        quarantine.quarantine("f-1", " ", HASH_A, "guardian")


def test_release_cannot_happen_without_active_quarantine(quarantine):
    with pytest.raises(ValueError, match="not currently quarantined"):
        quarantine.release(
            "f-1", new_evidence_hash=HASH_B, independent_reviewer="reviewer",
            owner_approved=True, reverified=True,
        )


def test_research_engine_refuses_quarantined_study_before_starting_cycle(tmp_path):
    from genesis_protocol.research.engine import ResearchEngine
    from genesis_protocol.research.models import Model
    from genesis_protocol.research.sources import offline_library
    from tests.test_research_engine import _study

    ledger = ResearchLedger(str(tmp_path / "engine-ledger.jsonl"))
    engine = ResearchEngine(ledger=ledger, report_dir=str(tmp_path / "reports"))
    engine.quarantine.quarantine("toy", "contradictory evidence", HASH_A, "reviewer")

    with pytest.raises(FindingQuarantined):
        engine.run(_study(), offline_library())

    # No new cycle, measurement, hypothesis or report was created by the refused run.
    assert len(ledger.entries()) == 1
    assert not (tmp_path / "reports" / "toy.md").exists()
