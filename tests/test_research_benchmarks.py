"""The benchmark suite is the engine's own exam: five published results, one false claim.

If the pipeline cannot reproduce a value that is public, it cannot discover a new
one; if it cannot refute a claim that is false, its support means nothing. Both
directions are asserted here, plus the honesty labels that keep a numerical
experiment from being described as a physical one.
"""

import pytest

from genesis_protocol.research.benchmarks import STUDIES, run_all, run_study

SUPPORTED_STUDIES = [
    "kepler_third_law",
    "pendulum_small_angle",
    "radioactive_decay",
    "free_fall_g",
]
NEGATIVE_CONTROL = "pendulum_amplitude_independence"

#: Studies whose data is generated from the value being checked. Passing them
#: exercises the method; it cannot support a claim about the world.
CIRCULAR_STUDIES = ["radioactive_decay", "free_fall_g", "ideal_gas_constant"]
#: A one-line arithmetic identity has no second method, so it cannot be verified
#: independently and must end unverified rather than supported.
UNVERIFIED_STUDIES = ["ideal_gas_constant"]
INDEPENDENT_STUDIES = ["kepler_third_law", "pendulum_small_angle"]


@pytest.fixture(scope="module")
def suite(tmp_path_factory):
    root = tmp_path_factory.mktemp("research")
    return run_all(ledger_path=str(root / "ledger.jsonl"),
                   report_dir=str(root / "reports"))


def test_every_study_reaches_a_terminal_state(suite):
    assert set(suite) == set(STUDIES)
    assert all(r.status in {"supported", "refuted", "unverified"} for r in suite.values())


def test_a_study_without_a_second_method_is_unverified_and_has_no_report(suite):
    """R = P*V/(n*T) is one arithmetic identity; there is no independent method.

    The honest outcome is 'unverified' with no report, not a 'supported' result
    that a reader could quote as evidence.
    """
    for study_id in UNVERIFIED_STUDIES:
        result = suite[study_id]
        assert result.status == "unverified", study_id
        assert result.claim_allowed is False
        assert not result.report_path
        assert result.verification["independent"] is False
        assert "no independent recomputation" in result.detail


def test_the_published_results_are_reproduced(suite):
    for study_id in SUPPORTED_STUDIES:
        result = suite[study_id]
        assert result.status == "supported", f"{study_id}: {result.detail}"
        assert result.verification["passed"] is True
        assert result.verification["independent"] is True, (
            f"{study_id} passed without an independent recomputation")


def test_a_circular_study_may_not_be_claimed(suite):
    """The data came from the value being checked, so the pass is a method check."""
    for study_id in CIRCULAR_STUDIES:
        result = suite[study_id]
        assert result.claim_allowed is False, study_id
        if result.status == "supported":
            assert ("reproduces the method" in result.detail
                    or "lineage is 'simulated'" in result.detail), result.detail
        else:
            assert result.status == "unverified" and not result.report_path


def test_an_independently_measured_study_may_be_claimed(suite):
    for study_id in INDEPENDENT_STUDIES:
        assert suite[study_id].claim_allowed is True, study_id


def test_no_result_may_be_published_without_the_owner(suite):
    assert all(r.publication_requires_owner is True for r in suite.values())


def test_the_false_hypothesis_is_refuted_and_only_that_one(suite):
    assert suite[NEGATIVE_CONTROL].status == "refuted"
    refuted = [k for k, r in suite.items() if r.status == "refuted"]
    assert refuted == [NEGATIVE_CONTROL]


def test_kepler_recovers_the_exponent_with_a_tight_fit(suite):
    result = suite["kepler_third_law"]
    assert abs(result.value - 1.5) < 0.01
    report = open(result.report_path, encoding="utf-8").read()
    assert "r2: 0.999" in report
    # the second, independent estimator agrees with the fit
    assert "method_gap" in report


def test_the_pendulum_period_matches_the_formula_at_small_amplitude(suite):
    result = suite["pendulum_small_angle"]
    expected = 2 * 3.141592653589793 * (1.0 / 9.80665) ** 0.5
    assert abs(result.value - expected) < 1e-3


def test_the_large_amplitude_ratio_matches_the_analytic_correction(suite):
    """T/T0 ~ 1 + theta^2/16 is the first-order correction for a nonlinear pendulum."""
    result = suite[NEGATIVE_CONTROL]
    amplitude = 0.5
    analytic = 1 + amplitude ** 2 / 16
    assert abs(result.value - analytic) < 2e-3


def test_the_decay_and_gravity_fits_recover_the_published_constants(suite):
    assert abs(suite["radioactive_decay"].value - 8.0252) < 0.05
    assert abs(suite["free_fall_g"].value - 9.80665) < 1e-3
    assert abs(suite["ideal_gas_constant"].value - 8.31446261815324) < 0.01


def test_a_refuted_study_leaves_no_report_behind(suite, tmp_path):
    refuted = suite[NEGATIVE_CONTROL]
    assert refuted.report_path == ""
    assert refuted.claim_allowed is False
    assert "refuted" in refuted.detail


def test_every_report_carries_its_own_provenance_and_claim_split(suite):
    for study_id in SUPPORTED_STUDIES:
        report = open(suite[study_id].report_path, encoding="utf-8").read()
        for marker in ("## Sources", "## Claims", "## Model", "## Experiment",
                       "## Measurement", "## Reproduction", "content sha256",
                       "spec sha256", "design:"):
            assert marker in report, f"{study_id} report is missing {marker}"
        for kind in ("**fact**", "**assumption**", "**hypothesis**"):
            assert kind in report, f"{study_id} report does not separate {kind}"


def test_no_report_claims_a_physical_experiment(suite):
    """Every study here is arithmetic, a published table or a numerical experiment."""
    forbidden = ("we measured in the laboratory", "our laboratory experiment")
    for study_id in SUPPORTED_STUDIES:
        report = open(suite[study_id].report_path, encoding="utf-8").read().lower()
        assert not any(phrase in report for phrase in forbidden)


def test_the_suite_leaves_a_verifiable_ledger(tmp_path):
    from genesis_protocol.research.ledger import ResearchLedger

    ledger_path = tmp_path / "ledger.jsonl"
    run_all(ledger_path=str(ledger_path), report_dir=str(tmp_path / "r"))
    ledger = ResearchLedger(str(ledger_path))
    assert ledger.verify()["ok"] is True
    kinds = {entry["kind"] for entry in ledger.entries()}
    assert "hypothesis_refuted" in kinds
    assert "stage:report" in kinds


def test_a_study_can_be_run_alone(tmp_path):
    result = run_study("radioactive_decay", ledger_path=str(tmp_path / "l.jsonl"),
                       report_dir=str(tmp_path / "r"))
    assert result.status == "supported"
    assert result.verification["checker"] != result.verification["produced_by"]


def test_publishing_a_discovery_is_owner_only():
    """The engine's own claim gate is backed by the constitution and the policy."""
    from genesis_protocol import constitution
    from genesis_protocol.agentic.policy import AgentPolicy

    assert constitution.check("publish_discovery").reserved is True
    decision = AgentPolicy().authorize_operation(None, "publish_discovery",
                                                owner_approved=True)
    assert decision.allowed is False
    assert decision.requires_owner_approval is True
