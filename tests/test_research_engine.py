"""The research engine must reproduce, refute and refuse - and never fake any of it.

The tests are written against the properties that make a research pipeline
trustworthy rather than the ones that make it look busy:

* a passing run writes a report that carries its own provenance;
* a failing run refutes the hypothesis permanently and writes **no** report;
* a producer cannot verify itself;
* two sources from one origin are one source;
* a fact without a source is refused at the door;
* the same study run twice produces the same report, bit for bit.
"""

import json

import pytest

from genesis_protocol.research.benchmarks import STUDIES, run_study
from genesis_protocol.research.claims import (
    ASSUMPTION,
    FACT,
    HYPOTHESIS,
    UNKNOWN,
    ClaimError,
    ClaimSet,
)
from genesis_protocol.research.cycle import (
    MissingEvidenceError,
    ResearchCycle,
    StageOrderError,
    VerificationRequiredError,
)
from genesis_protocol.research.engine import ResearchEngine, Study, StudyError
from genesis_protocol.research.hypothesis import HypothesisError
from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.research.models import Model, ModelError, kepler_third_law
from genesis_protocol.research.simulation import SimulationError, pendulum_period, rk4
from genesis_protocol.research.sources import (
    DATASET,
    Source,
    SourceError,
    SourceSet,
    offline_library,
)
from genesis_protocol.research.verification import (
    CrossMethodVerifier,
    IndependentVerifier,
    SelfVerificationError,
)


@pytest.fixture
def env(tmp_path):
    return {"ledger_path": str(tmp_path / "ledger.jsonl"),
            "report_dir": str(tmp_path / "reports")}


def _study(**overrides) -> Study:
    base = dict(  # noqa: C408 - keyword form is the readable one here
        id="toy",
        question="Does the toy series follow y = x?",
        why_it_matters="It exercises the pipeline.",
        source_id="nist_standard_gravity",
        model=kepler_third_law(),
        hypothesis_statement="y is linear in x with slope 1.",
        falsifiable_test="Fit the slope; outside 1 +/- 0.01 refutes it.",
        assumption="No noise.",
        would_change_if="A slope outside the tolerance.",
        quantity_name="slope",
        expected=1.0,
        tolerance=0.01,
        units="dimensionless",
        measurement=lambda payload: {"value": 1.0, "method": "toy",
                                     "produced_by": "toy-producer"},
        recompute=lambda evidence: 1.0,
        recompute_method="toy recomputation",
        experiment_design="Arithmetic.",
        procedure="Return 1.",
    )
    base.update(overrides)
    return Study(**base)


# --- the whole loop --------------------------------------------------------

def test_a_passing_study_writes_a_report_with_provenance(env):
    result = run_study("kepler_third_law", **env)
    assert result.status == "supported"
    assert result.claim_allowed is True
    report = open(result.report_path, encoding="utf-8").read()
    assert "verification: PASS" in report
    assert "content sha256" in report
    assert "spec sha256" in report
    assert "python3 -m genesis_protocol.research.benchmarks" in report
    assert result.report_hash in {result.report_hash} and len(result.report_hash) == 64


def test_a_failed_verification_refutes_and_writes_no_report(tmp_path):
    engine = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l.jsonl")),
                            report_dir=str(tmp_path / "reports"))
    study = _study(measurement=lambda p: {"value": 1.5, "method": "toy",
                                          "produced_by": "toy-producer"},
                   recompute=lambda evidence: 1.5)
    result = engine.run(study, offline_library())
    assert result.status == "refuted"
    assert result.report_path == ""
    assert not (tmp_path / "reports" / "toy.md").exists()
    assert engine.book.refuted()[0].id == "toy:h1"


def test_a_measurement_that_its_own_recomputation_contradicts_is_refused(tmp_path):
    """The caller cannot report one number and recompute another to get a pass."""
    engine = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l.jsonl")),
                            report_dir=str(tmp_path / "reports"))
    study = _study(measurement=lambda p: {"value": 1.0, "method": "toy",
                                          "produced_by": "toy-producer"},
                   recompute=lambda evidence: 2.0)
    with pytest.raises(SelfVerificationError, match="disagrees with the independent recomputation"):
        engine.run(study, offline_library())


def test_a_study_without_a_recomputation_is_unverified(tmp_path):
    engine = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l.jsonl")),
                            report_dir=str(tmp_path / "reports"))
    study = _study(recompute=None, recompute_method="")
    result = engine.run(study, offline_library())
    assert result.status == "unverified"
    assert result.claim_allowed is False
    assert result.report_path == ""
    assert not (tmp_path / "reports" / "toy.md").exists()
    assert engine.book.get("toy:h1").status == "inconclusive"
    assert engine.book.supported() == [], "the book must not call it supported"


def test_a_refuted_hypothesis_stays_refuted(env):
    engine = ResearchEngine(ledger=ResearchLedger(env["ledger_path"]),
                            report_dir=env["report_dir"])
    study = STUDIES["pendulum_amplitude_independence"]
    result = engine.run(study, offline_library())
    assert result.status == "refuted"
    refuted = engine.book.refuted()
    assert len(refuted) == 1
    assert "period" in refuted[0].statement
    with pytest.raises(HypothesisError):
        engine.book.support("pendulum_amplitude_independence:h1",
                            {"passed": True, "independent": True})


def test_the_same_study_reproduces_the_same_report(env):
    first = run_study("free_fall_g", **env)
    second = run_study("free_fall_g", **env)
    assert first.value == second.value
    assert first.report_hash == second.report_hash


def test_the_ledger_verifies_and_detects_tampering(env):
    run_study("radioactive_decay", **env)
    ledger = ResearchLedger(env["ledger_path"])
    assert ledger.verify()["ok"] is True

    path = env["ledger_path"]
    lines = open(path, encoding="utf-8").read().splitlines()
    entry = json.loads(lines[1])
    entry["payload"] = {"tampered": True}
    lines[1] = json.dumps(entry, sort_keys=True)
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    assert ResearchLedger(path).verify()["ok"] is False


# --- verification ---------------------------------------------------------

def test_a_producer_cannot_verify_itself():
    verifier = IndependentVerifier("genesis:kepler-fit")
    with pytest.raises(SelfVerificationError):
        verifier.verify(expected=1.5, actual=1.5, tolerance=0.01,
                        produced_by="genesis:kepler-fit", method="same")


def test_verification_reports_the_numbers_when_it_fails():
    result = IndependentVerifier("independent").verify(
        expected=1.0, actual=1.5, tolerance=0.01, produced_by="producer", method="m",
        recompute=lambda evidence: 1.5)
    assert result.passed is False
    assert result.independent is True
    assert ">" in result.detail


def test_a_name_change_alone_is_not_independence():
    """The finding: different verifier names used to be enough. They are not."""
    result = IndependentVerifier("independent").verify(
        expected=1.0, actual=1.0, tolerance=0.01, produced_by="producer", method="m")
    assert result.passed is True
    assert result.independent is False, "a number the caller asserts is not verification"
    assert "comparison, not a verification" in result.detail


def test_the_same_method_under_another_name_is_refused():
    with pytest.raises(SelfVerificationError, match="own method"):
        IndependentVerifier("independent").verify(
            expected=1.0, actual=1.0, tolerance=0.01, produced_by="producer",
            method="least squares", producer_method="least squares")


def test_a_value_that_does_not_survive_recomputation_is_refused():
    with pytest.raises(SelfVerificationError, match="disagrees with the independent recomputation"):
        IndependentVerifier("independent").verify(
            expected=1.0, actual=1.0, tolerance=0.01, produced_by="producer", method="m",
            recompute=lambda evidence: 2.0)


def test_cross_method_refuses_the_same_method_twice():
    verifier = CrossMethodVerifier("independent")
    with pytest.raises(SelfVerificationError):
        verifier.agree(primary={"exponent": 1.5, "method": "ols"},
                       secondary={"exponent": 1.5, "method": "ols"},
                       tolerance=0.01, produced_by="producer")


def test_cross_method_accepts_two_real_methods():
    verifier = CrossMethodVerifier("independent")
    result = verifier.agree(primary={"exponent": 1.4982, "method": "log-log ols"},
                            secondary={"exponent": 1.4985, "method": "ratio"},
                            tolerance=0.01, produced_by="producer")
    assert result.passed is True
    assert "log-log ols vs ratio" == result.method


def test_the_cycle_refuses_verification_without_independence(tmp_path):
    cycle = ResearchCycle("c1", ResearchLedger(str(tmp_path / "c1.jsonl")))
    for stage, evidence in [
        ("question", {"question": "q", "why_it_matters": "w"}),
        ("literature", {"sources": ["s"], "summary": "x"}),
        ("hypothesis", {"statement": "h", "falsifiable_test": "t"}),
        ("model", {"formalism": "f", "prediction": "p"}),
        ("experiment", {"design": "d", "procedure": "p"}),
        ("measurement", {"observations": {"v": 1}, "units": "u"}),
    ]:
        cycle.advance(stage, **evidence)
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", checker="same", passed=True, independent=False)
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", checker="x", passed=True, independent=True,
                      produced_by="x")


def test_a_stage_cannot_be_skipped(tmp_path):
    cycle = ResearchCycle("c2", ResearchLedger(str(tmp_path / "c2.jsonl")))
    with pytest.raises(MissingEvidenceError):
        cycle.advance("question", question="q")
    with pytest.raises(StageOrderError):
        cycle.advance("model", formalism="f", prediction="p")


# --- sources, claims, models ---------------------------------------------

def test_two_sources_from_one_origin_count_once():
    sources = SourceSet()
    sources.add(Source("a", "first copy", "same-upstream", DATASET, "cite a"))
    sources.add(Source("b", "second copy", "same-upstream", DATASET, "cite b"))
    sources.add(Source("c", "different", "other-upstream", DATASET, "cite c"))
    assert len(sources) == 3
    assert sources.independent_count() == 2
    assert sources.shared_origin_groups() == [["a", "b"]]
    assert "count once" in sources.independence_report()["note"]


def test_a_source_without_a_citation_is_refused():
    with pytest.raises(SourceError):
        SourceSet().add(Source("x", "t", "o", DATASET, "  "))


def test_duplicate_sources_are_refused():
    sources = SourceSet()
    sources.add(Source("a", "t", "o", DATASET, "cite"))
    with pytest.raises(SourceError):
        sources.add(Source("a", "t2", "o2", DATASET, "cite"))


def test_a_fact_needs_a_known_source():
    claims = ClaimSet({"real"})
    with pytest.raises(ClaimError):
        claims.add("no source", FACT)
    with pytest.raises(ClaimError):
        claims.add("unknown source", FACT, sources=["invented"])
    claims.add("sourced", FACT, sources=["real"])
    assert claims.counts()[FACT] == 1


def test_a_hypothesis_needs_a_falsifiable_test():
    with pytest.raises(ClaimError):
        ClaimSet().add("it will work", HYPOTHESIS)


def test_an_assumption_must_say_what_would_break_it():
    with pytest.raises(ClaimError):
        ClaimSet().add("ideal gas", ASSUMPTION)
    ClaimSet().add("ideal gas", ASSUMPTION, would_change_if="high pressure")


def test_an_unknown_is_recorded_not_hidden():
    claims = ClaimSet()
    claims.add("whether it holds at scale", UNKNOWN)
    assert claims.counts()[UNKNOWN] == 1


def test_a_model_must_state_its_assumptions():
    with pytest.raises(ModelError):
        Model(name="m", formalism="y=x", assumptions=[])


def test_a_study_needs_a_positive_tolerance():
    with pytest.raises(StudyError):
        _study(tolerance=0)


def test_a_study_with_an_unknown_source_is_refused(env):
    engine = ResearchEngine(ledger=ResearchLedger(env["ledger_path"]),
                            report_dir=env["report_dir"])
    with pytest.raises(StudyError):
        engine.run(_study(source_id="not-in-the-library"), offline_library())


# --- simulation -----------------------------------------------------------

def test_the_integrator_is_deterministic():
    first = pendulum_period(1.0, 9.80665, 0.02, dt=1e-3)
    second = pendulum_period(1.0, 9.80665, 0.02, dt=1e-3)
    assert first["measured_period"] == second["measured_period"]


def test_a_large_amplitude_is_slower_than_the_small_angle_formula():
    small = pendulum_period(1.0, 9.80665, 0.02, dt=1e-3)
    large = pendulum_period(1.0, 9.80665, 0.5, dt=1e-3)
    assert 1.0 < large["ratio"] < 1.03
    assert abs(small["ratio"] - 1.0) < 1e-3


def test_an_invalid_amplitude_is_refused():
    with pytest.raises(SimulationError):
        pendulum_period(1.0, 9.80665, 0.0)


def test_rk4_rejects_a_non_positive_step():
    with pytest.raises(SimulationError):
        rk4(lambda t, y: [0.0], [0.0], 0.0, 1.0, 0.0)
