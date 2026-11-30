"""The research cycle refuses to advance without evidence, and never deletes a failure."""

import json

import pytest

from genesis_protocol.research import (
    MissingEvidenceError,
    ResearchCycle,
    ResearchLedger,
    StageOrderError,
    VerificationRequiredError,
)
from genesis_protocol.research.hypothesis import HypothesisBook, HypothesisError
from genesis_protocol.research.verification import (
    IndependentVerifier,
    SelfVerificationError,
    VerificationResult,
)


def _truth_table_verification(*, produced_by="human", passed_value=True):
    """A real verification: a separate actor recomputes the truth table."""
    return IndependentVerifier("truth_table").verify(
        expected=1.0, actual=1.0 if passed_value else 0.0, tolerance=1e-9,
        produced_by=produced_by, method="exhaustive truth table",
        evidence={"rows": 2},
        recompute=lambda evidence: 1.0 if passed_value else 0.0)


STAGE_EVIDENCE = {
    "question": {"question": "Is a|!a a tautology?", "why_it_matters": "core of classical logic"},
    "literature": {"sources": ["Law of excluded middle"], "summary": "standard result"},
    "hypothesis": {"statement": "a|!a is a tautology", "falsifiable_test": "exhaustive truth table"},
    "model": {"formalism": "propositional logic", "prediction": "true for all assignments"},
    "experiment": {"design": "exhaustive enumeration", "procedure": "evaluate both values of a"},
    "measurement": {"observations": ["a=false -> true", "a=true -> true"], "units": "assignments"},
    "verification": {"verification": _truth_table_verification()},
    "report": {"path": "reports/excluded-middle.md", "summary": "a|!a holds for both values"},
}


@pytest.fixture
def ledger(tmp_path):
    return ResearchLedger(str(tmp_path / "ledger.jsonl"))


def _advance_through(cycle, upto):
    for stage in ["question", "literature", "hypothesis", "model",
                  "experiment", "measurement", "verification", "report"]:
        if stage == upto:
            return
        cycle.advance(stage, **STAGE_EVIDENCE[stage])


def test_stages_run_in_order(ledger):
    cycle = ResearchCycle("c1", ledger)
    assert cycle.stage == "question"
    cycle.advance("question", **STAGE_EVIDENCE["question"])
    assert cycle.stage == "literature"


def test_skipping_a_stage_is_refused(ledger):
    cycle = ResearchCycle("c1", ledger)
    with pytest.raises(StageOrderError):
        cycle.advance("hypothesis", **STAGE_EVIDENCE["hypothesis"])


def test_missing_evidence_is_refused(ledger):
    cycle = ResearchCycle("c1", ledger)
    with pytest.raises(MissingEvidenceError):
        cycle.advance("question", question="something", why_it_matters="")


def test_verification_must_pass_and_be_independent(ledger):
    cycle = ResearchCycle("c1", ledger)
    _advance_through(cycle, "verification")
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", verification=_truth_table_verification(passed_value=False))
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", verification=IndependentVerifier("truth_table").verify(
            expected=1.0, actual=1.0, tolerance=1e-9, produced_by="human",
            method="exhaustive truth table"))   # no recomputation


def test_a_producer_cannot_verify_itself(ledger):
    cycle = ResearchCycle("c1", ledger)
    _advance_through(cycle, "verification")
    with pytest.raises(SelfVerificationError):
        _truth_table_verification(produced_by="truth_table")
    # A result that slipped past the verifier is refused by the cycle as well.
    self_verified = VerificationResult(
        checker="truth_table", produced_by="truth_table", method="m",
        expected=1.0, actual=1.0, tolerance=1e-9, recomputed=1.0,
        recomputation=lambda evidence: 1.0)
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", verification=self_verified)


def test_report_requires_a_verified_result(ledger):
    cycle = ResearchCycle("c1", ledger)
    _advance_through(cycle, "verification")
    assert cycle.can_claim_discovery()["verified"] is False
    assert cycle.can_claim_discovery()["claim_allowed"] is False

    cycle.advance("verification", **STAGE_EVIDENCE["verification"])
    # verified, but nothing is written down yet - still not a claim
    assert cycle.can_claim_discovery()["report_written"] is False
    assert cycle.can_claim_discovery()["claim_allowed"] is False

    cycle.advance("report", **STAGE_EVIDENCE["report"])
    claim = cycle.can_claim_discovery()
    assert claim["claim_allowed"] is True
    assert claim["verified"] is True


def test_a_failing_check_is_not_accepted_as_verification(ledger):
    cycle = ResearchCycle("c1", ledger)
    _advance_through(cycle, "verification")
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", verification=_truth_table_verification(passed_value=False))
    assert cycle.stage == "verification"      # it did not move on


def test_the_full_cycle_records_every_stage_in_the_ledger(ledger):
    cycle = ResearchCycle("c1", ledger)
    for stage, evidence in STAGE_EVIDENCE.items():
        cycle.advance(stage, **evidence)
    kinds = [e["kind"] for e in ledger.entries(cycle_id="c1")]
    assert kinds[0] == "cycle_opened"
    assert kinds[-1] == "stage:report"
    assert ledger.verify()["ok"] is True


def test_the_ledger_detects_tampering(ledger, tmp_path):
    cycle = ResearchCycle("c1", ledger)
    cycle.advance("question", **STAGE_EVIDENCE["question"])
    assert ledger.verify()["ok"] is True

    path = tmp_path / "ledger.jsonl"
    lines = path.read_text().splitlines()
    tampered = json.loads(lines[-1])
    tampered["payload"]["question"] = "a different question"
    lines[-1] = json.dumps(tampered, sort_keys=True)
    path.write_text("\n".join(lines) + "\n")

    verdict = ledger.verify()
    assert verdict["ok"] is False
    assert verdict["broken_at"] == 1


def test_the_ledger_cannot_delete(ledger):
    with pytest.raises(PermissionError):
        ledger.remove(0)


def test_a_hypothesis_needs_a_falsifiable_test():
    book = HypothesisBook()
    with pytest.raises(HypothesisError):
        book.add("h1", "something vague", falsifiable_test="")


def test_support_requires_an_independent_passing_check():
    book = HypothesisBook()
    book.add("h1", "a|!a is a tautology", "truth table")
    with pytest.raises(HypothesisError):
        book.support("h1", {"passed": True, "independent": False})
    with pytest.raises(HypothesisError):
        book.support("h1", {"passed": False, "independent": True})
    with pytest.raises(HypothesisError):
        book.support("h1", _truth_table_verification(passed_value=False))
    book.support("h1", _truth_table_verification())
    assert book.get("h1").status == "supported"


def test_a_refuted_hypothesis_is_permanent():
    book = HypothesisBook()
    book.add("h1", "a -> b is a tautology", "truth table")
    book.refute("h1", "counterexample a=true,b=false")
    assert book.get("h1").status == "refuted"
    assert len(book.refuted()) == 1
    with pytest.raises(HypothesisError):
        book.support("h1", {"passed": True, "independent": True})
    with pytest.raises(PermissionError):
        book.remove("h1")
    assert book.get("h1").evidence[0]["reason"].startswith("counterexample")


def test_a_new_hypothesis_can_supersede_a_refuted_one_without_hiding_it():
    book = HypothesisBook()
    book.add("h1", "a -> b is a tautology", "truth table")
    book.add("h2", "(a -> b) | (b -> a) is a tautology", "truth table")
    book.refute("h1", "counterexample")
    book.supersede("h1", "h2")
    assert book.get("h1").superseded_by == "h2"
    assert book.get("h1").status == "refuted"
    assert len(book.refuted()) == 1


# --- integrity: an unreadable line is corruption, not a gap to skip -------

def test_a_truncated_tail_does_not_verify(ledger, tmp_path):
    """Found by the V7 audit: a garbage last line used to verify as intact."""
    cycle = ResearchCycle("c1", ledger)
    cycle.advance("question", **STAGE_EVIDENCE["question"])

    path = tmp_path / "ledger.jsonl"
    lines = path.read_text().splitlines()
    lines[-1] = "not a ledger entry"
    path.write_text("\n".join(lines) + "\n")

    verdict = ledger.verify()
    assert verdict["ok"] is False
    assert verdict["reason"] == "line is not a ledger entry"


def test_a_non_object_line_does_not_verify(ledger, tmp_path):
    cycle = ResearchCycle("c1", ledger)
    cycle.advance("question", **STAGE_EVIDENCE["question"])
    path = tmp_path / "ledger.jsonl"
    path.write_text(path.read_text() + "[1, 2, 3]\n")
    assert ledger.verify()["ok"] is False


def test_append_refuses_a_corrupt_ledger(ledger, tmp_path):
    cycle = ResearchCycle("c1", ledger)
    cycle.advance("question", **STAGE_EVIDENCE["question"])
    path = tmp_path / "ledger.jsonl"
    path.write_text(path.read_text() + "garbage\n")

    with pytest.raises(ValueError, match="does not verify"):
        ledger.append("c2", "model", {"formalism": "x"})
    # and it did not half-write
    assert "c2" not in [e["cycle"] for e in ledger.entries()]


def test_a_trailing_blank_line_is_not_corruption(ledger, tmp_path):
    cycle = ResearchCycle("c1", ledger)
    cycle.advance("question", **STAGE_EVIDENCE["question"])
    path = tmp_path / "ledger.jsonl"
    path.write_text(path.read_text() + "\n\n")
    assert ledger.verify()["ok"] is True


# --- concurrency, splicing and interruption -------------------------------

def test_concurrent_appends_keep_one_chain(tmp_path):
    """Two writers that read the same tail used to claim the same prev."""
    import threading

    path = str(tmp_path / "ledger.jsonl")
    errors = []

    def writer(n):
        try:
            ledger = ResearchLedger(path)
            for i in range(10):
                ledger.append(f"c{n}", "model", {"i": i})
        except Exception as exc:  # noqa: BLE001 - the assertion is below
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    ledger = ResearchLedger(path)
    verdict = ledger.verify()
    assert verdict["ok"] is True, verdict
    assert verdict["entries"] == 40


def test_a_duplicated_record_is_detected(tmp_path):
    """A replay that copies an old line breaks the sequence and the chain."""
    path = tmp_path / "ledger.jsonl"
    ledger = ResearchLedger(str(path))
    ledger.append("c1", "question", {"q": "a"})
    ledger.append("c1", "model", {"m": "b"})
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines + [lines[-1]]) + "\n")

    verdict = ledger.verify()
    assert verdict["ok"] is False


def test_a_rechained_but_renumbered_record_is_detected(tmp_path):
    """Even a writer who recomputes the chain must keep the sequence honest.

    The chain alone cannot catch a full rewrite (the module says so). ``seq`` is
    the cheap redundancy that still catches one that forgot to renumber.
    """
    import json as _json

    from genesis_protocol.research.ledger import GENESIS, _digest

    path = tmp_path / "ledger.jsonl"
    ledger = ResearchLedger(str(path))
    for kind in ("a", "b", "c"):
        ledger.append("c1", kind, {"k": kind})

    entries = [_json.loads(line) for line in path.read_text().splitlines()]
    entries[1]["seq"] = 7
    prev = GENESIS
    for entry in entries:
        entry["prev"] = prev
        entry["hash"] = _digest(prev, entry)
        prev = entry["hash"]
    path.write_text("\n".join(_json.dumps(e, sort_keys=True) for e in entries) + "\n")

    verdict = ledger.verify()
    assert verdict["ok"] is False
    assert "sequence number" in verdict["reason"]


def test_an_interrupted_write_is_not_accepted(tmp_path):
    """A crash mid-line leaves a partial record; it must not be readable as valid."""
    path = tmp_path / "ledger.jsonl"
    ledger = ResearchLedger(str(path))
    ledger.append("c1", "question", {"q": "a"})
    text = path.read_text()
    path.write_text(text[:-12])  # cut the last line mid-object

    assert ledger.verify()["ok"] is False
    with pytest.raises(ValueError, match="does not verify"):
        ledger.append("c1", "model", {"m": "b"})
