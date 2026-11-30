"""Real-data studies: pinned datasets, uncertainty, controls, novelty, honesty.

The point of these tests is not that the numbers are pretty. It is that the
pipeline cannot quietly promote a reproduction to a discovery, cannot analyse a
dataset that does not match its hash, and cannot pass a control that reproduced
the effect it was supposed to exclude.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from genesis_protocol.research import engine as engine_module
from genesis_protocol.research import novelty
from genesis_protocol.research.datasets import DatasetError, catalogue, integrity_report, load
from genesis_protocol.research.discovery import DiscoveryPipeline
from genesis_protocol.research.studies_real import CONTROLS, DESIGNS, NULL_VALUES, STUDIES, library
from genesis_protocol.research.uncertainty import (
    Estimate,
    autocorrelation,
    ols_slope,
    theil_sen_slope,
)


@pytest.fixture(scope="module")
def sources():
    return library()


# -- datasets --------------------------------------------------------------
def test_every_pinned_dataset_matches_its_hash():
    report = integrity_report()
    assert report["ok"] is True
    assert set(report["datasets"]) == {"noaa_mauna_loa_co2_monthly",
                                       "silso_sunspots_yearly"}


def test_a_tampered_copy_is_refused(tmp_path):
    manifest = Path(catalogue()["silso_sunspots_yearly"].path).parent
    shutil.copy(manifest / "PROVENANCE.json", tmp_path / "PROVENANCE.json")
    (tmp_path / "SN_y_tot_V2.0.csv").write_text("1700.5;999.9;-1;-1;1\n", encoding="utf-8")

    with pytest.raises(DatasetError, match="does not match its pin"):
        catalogue(tmp_path / "PROVENANCE.json")["silso_sunspots_yearly"].verify()


def test_an_unknown_dataset_is_named_in_the_error():
    with pytest.raises(DatasetError, match="unknown dataset"):
        load("no_such_dataset")


def test_the_loaded_payload_carries_its_provenance():
    payload = load("silso_sunspots_yearly")
    assert payload["row_count"] > 300
    assert payload["citation"] and payload["licence"] and payload["url"]
    assert len(payload["sha256"]) == 64


# -- uncertainty -----------------------------------------------------------
def test_ols_and_theil_sen_agree_on_clean_data():
    xs = [float(i) for i in range(20)]
    ys = [2.5 * x + 1.0 for x in xs]
    ols = ols_slope(xs, ys)
    robust = theil_sen_slope(xs, ys)
    assert ols.value == pytest.approx(2.5)
    assert robust.value == pytest.approx(2.5)
    assert ols.z(robust) < 3.0


def test_theil_sen_resists_an_outlier_that_moves_ols():
    xs = [float(i) for i in range(20)]
    ys = [2.5 * x + 1.0 for x in xs]
    ys[-1] += 500.0
    assert abs(ols_slope(xs, ys).value - 2.5) > 1.0
    assert theil_sen_slope(xs, ys).value == pytest.approx(2.5, abs=0.1)


def test_autocorrelation_finds_a_known_period():
    period = 11
    series = [1.0 if i % period == 0 else -0.2 for i in range(220)]
    estimate = autocorrelation(series, period)
    assert estimate.value > 0.9
    assert estimate.stderr > 0
    low, high = estimate.ci95()
    assert low < estimate.value < high


def test_an_estimate_refuses_nonsense():
    with pytest.raises(ValueError):
        Estimate(float("nan"), 0.1, 10, "nan")
    with pytest.raises(ValueError):
        Estimate(1.0, -0.1, 10, "negative error")


# -- studies and controls --------------------------------------------------
@pytest.mark.parametrize("study_id", sorted(STUDIES))
def test_measurements_are_deterministic(study_id, sources):
    study = STUDIES[study_id]
    payload = sources[study.source_id].payload
    first = study.measurement(payload)
    second = study.measurement(payload)
    assert first == second, "a measurement that moves between calls is not a measurement"
    assert first["stderr"] > 0, "every real-data study must report its uncertainty"
    assert first["n"] > 0


@pytest.mark.parametrize("study_id", sorted(STUDIES))
def test_the_second_method_reproduces_the_first(study_id, sources):
    study = STUDIES[study_id]
    payload = sources[study.source_id].payload
    measured = study.measurement(payload)["value"]
    recomputed = study.recompute({"source": payload, "study": study_id})
    assert abs(recomputed - measured) <= study.tolerance


@pytest.mark.parametrize("study_id", sorted(STUDIES))
def test_the_negative_control_cannot_reproduce_the_effect(study_id, sources):
    study = STUDIES[study_id]
    control = CONTROLS[study_id](sources[study.source_id].payload)
    gap = abs(control - study.expected)
    assert gap > study.tolerance, (
        f"{study_id}: the control measured {control:.4g}, within {study.tolerance} of "
        f"the predicted {study.expected:.4g} - the procedure finds the effect where it "
        "should be absent"
    )


@pytest.mark.parametrize("study_id", sorted(STUDIES))
def test_every_design_is_discriminating(study_id):
    design = DESIGNS[study_id]
    assert design.discriminating()
    assert len(design.predictions) >= 2
    assert design.controls


# -- novelty ---------------------------------------------------------------
def test_novelty_never_certifies_a_discovery():
    assessment = novelty.assess(
        measured=Estimate(9.9, 0.01, 100, "test"),
        expected=1.0, tolerance=0.1, null_value=0.0,
        literature_records=5, independent_origins=3, measurement_trusted=True,
    )
    assert assessment.novel_claim is False
    assert assessment.kind in novelty.KINDS
    assert assessment.requires_owner_review is True


def test_within_tolerance_is_a_reproduction():
    assessment = novelty.assess(measured=Estimate(1.02, 0.01, 50, "test"),
                                expected=1.0, tolerance=0.05, measurement_trusted=True)
    assert assessment.kind == novelty.REPRODUCTION


def test_a_smaller_but_real_effect_is_estimator_disagreement():
    assessment = novelty.assess(measured=Estimate(0.40, 0.10, 20, "test"),
                                expected=1.0, tolerance=0.5, null_value=0.0,
                                measurement_trusted=True)
    assert assessment.kind == novelty.ESTIMATOR_DISAGREEMENT
    assert "not a new law" in assessment.reason


def test_absence_of_literature_is_never_novelty():
    assessment = novelty.assess(measured=Estimate(0.5, 0.02, 20, "test"),
                                expected=1.0, tolerance=0.1, literature_records=0,
                                measurement_trusted=True)
    assert assessment.kind == novelty.UNRESOLVED_NO_LITERATURE
    assert assessment.novel_claim is False


def test_an_untrusted_number_is_not_classified():
    assessment = novelty.assess(measured=Estimate(1.0, 0.01, 10, "test"),
                                expected=1.0, tolerance=0.1, measurement_trusted=False)
    assert assessment.kind == novelty.UNRESOLVED_NO_CLAIM


# -- the loop end to end ---------------------------------------------------
def test_the_sunspot_study_runs_the_whole_loop(tmp_path, sources):
    study_id = "sunspot_cycle_period"
    study = STUDIES[study_id]
    payload = sources[study.source_id].payload

    report = DiscoveryPipeline(report_dir=tmp_path).run(
        study, sources,
        design=DESIGNS[study_id],
        literature_query="sunspot cycle period",
        network=False,
        negative_control=lambda: CONTROLS[study_id](payload),
        null_value=NULL_VALUES[study_id],
    )

    assert report.verdict == "reproduction"
    assert report.stages["control"]["ok"] is True
    assert report.discrimination["ok"] is True
    assert "Schwabe" in report.discrimination["winner"]
    assert report.novelty["kind"] == novelty.REPRODUCTION
    assert report.novelty["novel_claim"] is False
    assert report.discovery_claim_allowed is False
    assert report.uncertainty["stderr"] > 0

    body = Path(report.report_path).read_text(encoding="utf-8")
    for section in ("## Uncertainty", "## Hypothesis discrimination",
                    "## Novelty assessment", "## Limitations", "## Artifacts"):
        assert section in body
    assert report.report_hash[:16] in body


def test_the_amplitude_study_refuses_to_claim_a_separated_result(tmp_path, sources):
    """A design too coarse to separate its hypotheses must say so."""
    study_id = "mauna_loa_seasonal_amplitude"
    study = STUDIES[study_id]
    payload = sources[study.source_id].payload

    report = DiscoveryPipeline(report_dir=tmp_path).run(
        study, sources,
        design=DESIGNS[study_id],
        network=False,
        negative_control=lambda: CONTROLS[study_id](payload),
        null_value=NULL_VALUES[study_id],
    )

    assert report.discrimination["ok"] is False
    assert "cannot separate" in report.discrimination["detail"]
    assert report.discovery_claim_allowed is False
    assert "did not separate the competing hypotheses" in report.discovery_claim_reason
    assert report.verdict == "refuted"
    assert report.novelty["kind"] == novelty.ESTIMATOR_DISAGREEMENT


def test_the_report_hash_survives_a_different_machine(tmp_path, sources, monkeypatch):
    study_id = "sunspot_cycle_period"
    study = STUDIES[study_id]
    payload = sources[study.source_id].payload

    def run():
        return DiscoveryPipeline(report_dir=tmp_path).run(
            study, sources, design=DESIGNS[study_id], network=False,
            negative_control=lambda: CONTROLS[study_id](payload),
            null_value=NULL_VALUES[study_id],
        )

    first = run()
    monkeypatch.setattr(engine_module.platform, "platform", lambda: "Some-Other-Host")
    second = run()

    assert first.verdict == second.verdict
    assert first.uncertainty["value"] == second.uncertainty["value"]
    assert first.report_hash == second.report_hash, (
        "the discovery report hash still covers the machine; a rerun elsewhere must "
        "reproduce it")
