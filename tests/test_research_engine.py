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
    VerificationResult,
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


def _cycle_to_measurement(cycle):
    for stage, evidence in [
        ("question", {"question": "q", "why_it_matters": "w"}),
        ("literature", {"sources": ["s"], "summary": "x"}),
        ("hypothesis", {"statement": "h", "falsifiable_test": "t"}),
        ("model", {"formalism": "f", "prediction": "p"}),
        ("experiment", {"design": "d", "procedure": "p"}),
        ("measurement", {"observations": {"v": 1}, "units": "u"}),
    ]:
        cycle.advance(stage, **evidence)
    return cycle


def test_the_cycle_refuses_verification_without_independence(tmp_path):
    cycle = _cycle_to_measurement(
        ResearchCycle("c1", ResearchLedger(str(tmp_path / "c1.jsonl"))))
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", checker="same", passed=True, independent=False)
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", checker="x", passed=True, independent=True,
                      produced_by="x")


def test_the_cycle_refuses_a_dict_of_booleans(tmp_path):
    """The old forgery: a dict that says it passed and was independent."""
    cycle = _cycle_to_measurement(
        ResearchCycle("c2", ResearchLedger(str(tmp_path / "c2.jsonl"))))
    forged = {"checker": "checker", "produced_by": "producer", "method": "m",
              "passed": True, "independent": True, "expected": 1.0,
              "actual": 1.0, "tolerance": 0.1}
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", verification=forged)
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", **forged)
    assert cycle.stage == "verification"
    assert cycle.can_claim_discovery()["claim_allowed"] is False


def test_the_cycle_refuses_a_hand_built_result_with_no_recomputation(tmp_path):
    """A result object is not enough: something must have been recomputed."""
    cycle = _cycle_to_measurement(
        ResearchCycle("c3", ResearchLedger(str(tmp_path / "c3.jsonl"))))
    hand_built = VerificationResult(
        checker="checker", produced_by="producer", method="m",
        expected=1.0, actual=1.0, tolerance=0.1)
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", verification=hand_built)
    assert cycle.can_claim_discovery()["claim_allowed"] is False


def test_a_result_whose_recomputation_does_not_reproduce_is_refused(tmp_path):
    cycle = _cycle_to_measurement(
        ResearchCycle("c4", ResearchLedger(str(tmp_path / "c4.jsonl"))))
    liar = VerificationResult(
        checker="checker", produced_by="producer", method="m",
        expected=1.0, actual=1.0, tolerance=0.1, recomputed=1.0,
        recomputation=lambda evidence: 42.0)
    with pytest.raises(VerificationRequiredError):
        cycle.advance("verification", verification=liar)


def test_a_real_verification_result_completes_the_stage(tmp_path):
    cycle = _cycle_to_measurement(
        ResearchCycle("c5", ResearchLedger(str(tmp_path / "c5.jsonl"))))
    real = IndependentVerifier("checker").verify(
        expected=1.0, actual=1.0, tolerance=0.1, produced_by="producer",
        method="m", evidence={"x": 1}, recompute=lambda evidence: 1.0)
    cycle.advance("verification", verification=real)
    assert cycle.stage == "report"


def test_editing_the_record_dict_does_not_grant_a_claim(tmp_path):
    """The ledger record is a plain dict; a claim must not read it."""
    cycle = _cycle_to_measurement(
        ResearchCycle("c6", ResearchLedger(str(tmp_path / "c6.jsonl"))))
    cycle.records["verification"] = {"stage": "verification", "evidence": {
        "passed": True, "independent": True, "checker": "a", "produced_by": "b"}}
    cycle.records["report"] = {"stage": "report", "evidence": {"path": "p", "summary": "s"}}
    assert cycle._has_verified_result() is False
    assert cycle.can_claim_discovery()["claim_allowed"] is False


# --- provenance: lineage, not a caller boolean ---------------------------

def _study_with(lineage, *, expected=1.0, measurement_value=1.0, recompute=None):
    from genesis_protocol.research.engine import Study
    return Study(
        id="prov", question="q", why_it_matters="w", source_id="nasa_planetary_fact_sheet",
        model=kepler_third_law(), hypothesis_statement="h", falsifiable_test="t",
        assumption="a", would_change_if="x", quantity_name="g", expected=expected,
        tolerance=0.01, units="m/s^2",
        measurement=lambda payload: {"value": measurement_value, "method": "fit",
                                     "produced_by": "producer"},
        experiment_design="d", procedure="p",
        recompute=recompute or (lambda evidence: measurement_value),
        recompute_method="second method",
        provenance=lineage,
    )


def test_a_lineage_that_consumed_the_answer_is_circular_even_if_the_boolean_is_false(tmp_path):
    """The old flag is not consulted: the declared inputs decide."""
    from genesis_protocol.research.engine import Provenance

    engine = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l.jsonl")),
                            report_dir=str(tmp_path / "reports"))
    study = _study_with(Provenance(kind="simulated", generator="gen", derived_from=("g",)))
    assert study.data_derived_from_expected is False
    result = engine.run(study, offline_library())
    assert result.claim_allowed is False
    assert "generated from the value being checked" in result.detail


def test_an_undeclared_lineage_cannot_claim(tmp_path):
    engine = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l.jsonl")),
                            report_dir=str(tmp_path / "reports"))
    result = engine.run(_study_with(None), offline_library())
    assert result.status == "supported"
    assert result.claim_allowed is False
    assert "lineage is 'undeclared'" in result.detail


def test_a_published_lineage_needs_a_source_id_to_claim(tmp_path):
    from genesis_protocol.research.engine import Provenance

    engine = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l.jsonl")),
                            report_dir=str(tmp_path / "reports"))
    unnamed = engine.run(_study_with(Provenance(kind="published")), offline_library())
    assert unnamed.claim_allowed is False, "a published lineage must name its source"

    fresh = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l2.jsonl")),
                           report_dir=str(tmp_path / "reports2"))
    named = fresh.run(
        _study_with(Provenance(kind="published", source_id="nasa_planetary_fact_sheet")),
        offline_library())
    assert named.claim_allowed is True


def test_a_simulated_lineage_never_claims_even_when_the_value_matches(tmp_path):
    from genesis_protocol.research.engine import Provenance

    engine = ResearchEngine(ledger=ResearchLedger(str(tmp_path / "l.jsonl")),
                            report_dir=str(tmp_path / "reports"))
    result = engine.run(
        _study_with(Provenance(kind="simulated", generator="gen", derived_from=("other",))),
        offline_library())
    assert result.claim_allowed is False
    assert "lineage is 'simulated'" in result.detail


def test_the_claim_decision_records_the_lineage(tmp_path):
    from genesis_protocol.research.engine import Provenance

    ledger_path = str(tmp_path / "l.jsonl")
    engine = ResearchEngine(ledger=ResearchLedger(ledger_path),
                            report_dir=str(tmp_path / "reports"))
    engine.run(_study_with(Provenance(kind="simulated", generator="gen",
                                      derived_from=("g",))), offline_library())
    decisions = [e for e in ResearchLedger(ledger_path).entries()
                 if e.get("kind") == "claim_decision"]
    assert decisions and decisions[-1]["payload"]["provenance"]["derived_from"] == ["g"]
    assert decisions[-1]["payload"]["circular"] is True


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
